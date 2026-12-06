"""한 턴의 처리 흐름: 승인 대기 처리 → 요청 분류 → (실행 | 승인 요청 | 되묻기 | 대화)."""
from __future__ import annotations

import re

from typing import Callable

from .actions import ActionEngine, OpsError
from .chat import Conversation
from .core import ACTION, CLARIFY, Plan, Planner, Risk
from .llm import LLMError
from .security import PendingApproval, Reply, SecurityError, needs_approval, parse_reply

Writer = Callable[..., None]

_RECALL = re.compile(
    r"(던|었던|았던)\s*적\s*(이\s*)?(있|없)"          # 켰던 적 있어, 말했던 적 있나
    r"|했었|말했었|얘기했었|었었"                       # 했었나, 말했었지
    r"|기억\s*(나|해|하니|하냐|안\s*나)"              # 기억나?, 기억해?
    r"|뭐였(지|더라|어|냐)|뭐라고\s*했|라고\s*했(지|었|나|더라)"  # 뭐였지, 언제라고 했지
    r"|(저번|지난번|예전|전에|아까)\S*\s.*(했|말|얘기|이야기)"  # 저번에 ~ 얘기한 거
)


_FORGET = re.compile(r"지워|지우|삭제|잊어|잊어버려|없애")


def is_recall_question(text: str) -> bool:
    # "저번에 스키 얘기한 거 지워"처럼 지우라는 요청은 기억 찾기가 아니라 분류기로 보낸다
    return bool(_RECALL.search(text)) and not _FORGET.search(text)


class Assistant:
    def __init__(
        self,
        conv: Conversation,
        planner: Planner | None,
        engine: ActionEngine | None,
        write: Writer = print,
        debug: bool = False,
        memory_search=None,
    ) -> None:
        self.conv = conv
        self.planner = planner
        self.engine = engine
        self.write = write
        self.debug = debug
        self.pending: PendingApproval | None = None
        self.exit_requested = False  # True가 되면 화면(CLI/GUI)이 종료 절차를 밟는다
        self.memory_search = memory_search  # 검색어 → SearchHit 목록 (None이면 기억 검색 꺼짐)

    def handle(self, text: str) -> None:
        if self.pending and self._handle_pending(text):
            return

        # "~던 적 있어", "~했었나", "기억나" 같은 기억 질문은 분류기 없이 바로 기억을 찾는다
        if self.memory_search and is_recall_question(text):
            self._recall(text, text)
            return

        if self.planner:
            plan = self.planner.plan(text, self.conv.history)
            if self.debug and plan.errors:
                self.write(f"[디버그] 계획 검증 실패 → 일반 대화로 처리: {plan.errors}")
            if plan.kind == CLARIFY:
                self.write(f"아르젠> {plan.question}")
                self.conv.add_exchange(text, plan.question)
                return
            if plan.kind == ACTION:
                searches = [a for a in plan.actions if a.tool == "memory.search"]
                if searches and len(searches) == len(plan.actions):
                    self._recall(text, " ".join(a.args["query"] for a in searches))
                    return
                plan.actions = [a for a in plan.actions if a.tool != "memory.search"]
                if self.engine and plan.actions and all(a.tool == "clipboard.read" for a in plan.actions):
                    self._with_clipboard(text)
                    return
                self._fill_clipboard_text(plan)
                self._handle_action(text, plan)
                return

        self._chat(text)

    def _recall(self, text: str, query: str) -> None:
        """예전 대화를 찾아서 참고 자료로 붙인 뒤 대화로 답한다."""
        hits = self.memory_search(query) if self.memory_search else []
        if self.debug:
            self.write(f"[디버그] 기억 검색 '{query}': {len(hits)}건")
        if hits:
            lines = [f"- ({h.date} {h.kind}) {h.text}" for h in hits]
            context = ("[참고: 예전 대화 기록에서 찾은 내용. 질문과 관련된 것만 활용하고 날짜를 함께 말한다. "
                       "기록에 실제로 있는 일만 말하고, 추측해서 덧붙이지 않는다. "
                       "관련 기록이 없으면 기억나지 않는다고 말한다]\n"
                       + "\n".join(lines))
        else:
            context = "[참고: 예전 대화 기록에서 관련 내용을 찾지 못했다. 지어내지 말고 기억나지 않는다고 말한다]"
        self._chat(text, context)

    def _with_clipboard(self, text: str) -> None:
        """복사한 글을 참고 자료로 붙여서 대화로 답한다 (요약·번역·설명)."""
        try:
            clip = self.engine.read_clipboard()
        except OpsError as e:
            self.write(f"아르젠> {e}")
            self.conv.add_exchange(text, f"[클립보드] {e}")
            return
        context = ("[참고: 사용자가 복사해 둔 글(클립보드). 사용자의 요청대로 이 글을 요약·번역·설명한다. "
                   "글에 없는 내용은 지어내지 않는다]\n" + clip)
        self._chat(text, context)

    def _fill_clipboard_text(self, plan) -> None:
        """'방금 답변 복사해줘': 복사할 글이 비어 있으면 아르젠의 직전 답변을 넣는다."""
        for a in plan.actions:
            if a.tool == "clipboard.write" and not (a.args.get("text") or "").strip():
                a.args["text"] = self._last_reply()

    def _last_reply(self) -> str:
        for m in reversed(self.conv.history):
            if m.role == "assistant" and not m.content.startswith("["):
                return m.content.strip()
        return ""

    # --- 내부 ---
    def _handle_pending(self, text: str) -> bool:
        """승인 대기 중인 계획 처리. True면 이번 입력 처리 완료."""
        pending, self.pending = self.pending, None
        reply = parse_reply(text)
        if pending.expired():
            if reply is Reply.OTHER:
                return False
            self.write("아르젠> 승인 대기 시간이 지나서 취소했어요. 다시 말씀해 주세요.")
            self.conv.add_exchange(text, "[작업 취소 - 시간 초과]")
            return True
        if reply is Reply.APPROVE:
            self._run(text, pending.plan, pending.fp)
            return True
        if reply is Reply.DENY:
            self.write("아르젠> 알겠어요, 취소했어요.")
            self.conv.add_exchange(text, "[작업 취소]")
            return True
        self.write("(대기 중이던 작업은 취소했어요.)")
        return False

    def _handle_action(self, text: str, plan: Plan) -> None:
        if any(a.tool == "arzen.exit" for a in plan.actions):
            others = [a for a in plan.actions if a.tool != "arzen.exit"]
            if not others:
                self.write("아르젠> 알겠어요, 종료할게요. 이번 대화는 기억으로 정리해 둘게요.")
                self.conv.add_exchange(text, "[아르젠 종료]")
                self.exit_requested = True
                return
            # 다른 작업과 섞여 있으면 종료는 빼고 진행한다 (승인 대기 중에 꺼지는 일이 없게)
            plan.actions = others
            self.write("(아르젠 종료는 다른 작업이 끝난 뒤에 따로 말씀해 주세요.)")
        if self.engine is None:
            self.write(f"아르젠> 이렇게 하려고 해요.\n{plan.describe()}\n(이 환경에서는 실행할 수 없어서 계획만 보여드려요.)")
            self.conv.add_exchange(text, f"[작업 계획]\n{plan.describe()}")
            return
        saves = [a for a in plan.actions if a.tool == "routine.save"]
        if saves:
            self._save_routines(text, saves)
            return
        if any(a.tool == "skill.create" for a in plan.actions):
            self.write("(할 수 있는 도구가 없어서 새 기능을 만드는 중이에요. 잠시만요...)")
        if any(a.tool == "skill.fix" for a in plan.actions):
            self.write("(기능 코드를 고치는 중이에요. 잠시만요...)")
        try:
            self.engine.prepare(plan)  # 파일 작업은 승인 전에 실제 대상을 확정
        except OpsError as e:
            self.write(f"아르젠> {e}")
            self.conv.add_exchange(text, f"[작업 준비 실패] {e}")
            return
        if not needs_approval(plan):
            self._run(text, plan, None)
            return
        self.pending = PendingApproval(plan)
        notice = ""
        if plan.max_risk is Risk.DANGER:
            notice = "\n※ 위 파일들은 휴지통으로 이동해요."
        self.write(f"아르젠> 이렇게 할게요.\n{plan.describe()}{notice}\n실행할까요? (응 / 아니)")
        self.conv.add_exchange(text, f"[작업 계획 - 승인 대기]\n{plan.describe()}")

    def _save_routines(self, text: str, saves: list) -> None:
        """루틴 저장: 루틴 내용(문장)을 분류기로 작업 계획으로 바꿔 저장한다. 저장 자체는 아무것도 실행하지 않는다."""
        results = []
        for a in saves:
            sub = self.planner.plan(a.args["request"], None) if self.planner else None
            if sub is None or sub.kind != ACTION:
                results.append(f"'{a.args['name']}' 루틴의 작업을 이해하지 못했어요. 작업을 조금 더 구체적으로 말해 주세요.")
                continue
            try:
                results.append(self.engine.routines.save(a.args["name"], sub.actions))
            except OpsError as e:
                results.append(str(e))
        reply = "\n".join(results)
        self.write(f"아르젠> {reply}")
        self.conv.add_exchange(text, f"[루틴]\n{reply}")

    def _run(self, text: str, plan: Plan, approved_fp: str | None) -> None:
        try:
            report = self.engine.run(plan, approved_fp)
        except SecurityError as e:
            self.write(f"아르젠> {e}")
            self.conv.add_exchange(text, f"[실행 거부] {e}")
            return
        self.write(f"아르젠> {report.describe()}")
        self.conv.add_exchange(text, f"[실행 결과]\n{report.describe()}")

    def _chat(self, text: str, context: str = "") -> None:
        self.write("아르젠> ", end="", flush=True)
        try:
            for chunk in self.conv.ask_stream(text, context):
                self.write(chunk, end="", flush=True)
            self.write("")
        except LLMError as e:
            self.write(f"\n[오류] {e}")
        except KeyboardInterrupt:
            self.write("\n(응답 중단)")
