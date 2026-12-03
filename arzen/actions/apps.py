"""앱 별칭 데이터베이스.

launch 후보는 위에서부터 차례로 시도한다.
- "uri:..."   : URI 스킴으로 실행 (예: steam://)
- "shell:..." : Windows App Paths 등록 이름으로 실행 (예: chrome, notepad)
- 그 외       : 실행 파일 경로 (%LOCALAPPDATA% 같은 환경변수 사용 가능), args 함께 전달
모든 후보가 실패하면 시작 메뉴 바로가기에서 별칭으로 찾는다.

※ 경로/URI는 일반적인 설치 위치 기준이며, PC마다 다를 수 있다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Launch:
    target: str
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppEntry:
    id: str
    title: str
    aliases: tuple[str, ...]
    launch: tuple[Launch, ...] = ()
    processes: tuple[str, ...] = ()          # 종료 대상 실행 파일 이름
    shortcut_names: tuple[str, ...] = ()     # 시작 메뉴에서 찾을 이름 (없으면 aliases 사용)


RIOT = r"C:\Riot Games\Riot Client\RiotClientServices.exe"

APPS: tuple[AppEntry, ...] = (
    AppEntry("chrome", "크롬", ("크롬", "구글 크롬", "chrome"),
             (Launch("shell:chrome"),), ("chrome.exe",), ("Google Chrome",)),
    AppEntry("edge", "엣지", ("엣지", "edge", "마이크로소프트 엣지"),
             (Launch("shell:msedge"),), ("msedge.exe",), ("Microsoft Edge",)),
    AppEntry("discord", "디스코드", ("디코", "디스코드", "discord"),
             (Launch(r"%LOCALAPPDATA%\Discord\Update.exe", ("--processStart", "Discord.exe")),),
             ("Discord.exe",), ("Discord",)),
    AppEntry("steam", "스팀", ("스팀", "steam"),
             (Launch("uri:steam://open/main"),), ("steam.exe",), ("Steam",)),
    AppEntry("league", "리그 오브 레전드", ("롤", "리그 오브 레전드", "리그오브레전드", "lol", "league of legends"),
             (Launch(RIOT, ("--launch-product=league_of_legends", "--launch-patchline=live")),),
             ("LeagueClient.exe", "League of Legends.exe"), ("League of Legends",)),
    AppEntry("valorant", "발로란트", ("발로", "발로란트", "valorant"),
             (Launch(RIOT, ("--launch-product=valorant", "--launch-patchline=live")),),
             ("VALORANT.exe", "VALORANT-Win64-Shipping.exe"), ("VALORANT",)),
    AppEntry("riot", "라이엇 클라이언트", ("라이엇", "라이엇 클라이언트", "riot", "riot client"),
             (Launch(RIOT),), ("Riot Client.exe", "RiotClientServices.exe"), ("Riot Client",)),
    AppEntry("overwatch", "오버워치", ("옵치", "오버워치", "overwatch"),
             (), ("Overwatch.exe",), ("Overwatch",)),
    AppEntry("battlenet", "배틀넷", ("배틀넷", "battle.net", "battlenet"),
             (), ("Battle.net.exe",), ("Battle.net",)),
    AppEntry("obs", "OBS", ("옵스", "obs", "obs 스튜디오", "obs studio"),
             (), ("obs64.exe",), ("OBS Studio",)),
    AppEntry("kakaotalk", "카카오톡", ("카톡", "카카오톡", "kakaotalk"),
             (), ("KakaoTalk.exe",), ("카카오톡", "KakaoTalk")),
    AppEntry("vscode", "VS Code", ("vscode", "vs code", "브이에스코드", "비주얼 스튜디오 코드", "visual studio code"),
             (), ("Code.exe",), ("Visual Studio Code",)),
    AppEntry("notepad", "메모장", ("메모장", "notepad"),
             (Launch("shell:notepad"),), ("Notepad.exe", "notepad.exe")),
    AppEntry("calculator", "계산기", ("계산기", "calculator", "calc"),
             (Launch("shell:calc"),), ("CalculatorApp.exe",)),
    AppEntry("explorer", "파일 탐색기", ("탐색기", "파일 탐색기", "explorer"),
             (Launch("shell:explorer"),), ()),  # 종료 금지 (시스템 셸)
)


def normalize(name: str) -> str:
    return re.sub(r"[\s\-_.]+", "", name.strip().lower())


_INDEX = {normalize(alias): app for app in APPS for alias in (*app.aliases, app.title, app.id)}


def find_app(name: str) -> AppEntry | None:
    return _INDEX.get(normalize(name))


# ---------------- 사용자 등록 앱 (apps.json) ----------------
_SAFE_IMAGE = re.compile(r"^[A-Za-z0-9 ._\-()]{1,80}$")


class AppRegistry:
    """기본 앱 목록 + 사용자가 apps.json에 등록한 앱. 같은 별칭이면 사용자 등록이 우선."""

    def __init__(self, user_apps: tuple[AppEntry, ...] | list[AppEntry] = ()) -> None:
        self.user_apps = tuple(user_apps)
        user_keys = {k for app in self.user_apps for k in _keys(app)}
        # 사용자 앱과 별칭이 하나라도 겹치는 기본 앱은 통째로 대체한다
        # (일부 별칭만 남으면 "롤"과 "리그 오브 레전드"가 서로 다른 경로로 실행되는 일이 생김)
        builtin = tuple(app for app in APPS if not (set(_keys(app)) & user_keys))
        self._apps = builtin + self.user_apps
        self._index: dict[str, AppEntry] = {}
        for app in self._apps:  # 사용자 앱끼리 겹치면 뒤에 쓴 항목이 우선
            for key in _keys(app):
                self._index[key] = app

    def find(self, name: str) -> AppEntry | None:
        return self._index.get(normalize(name))

    def all(self) -> tuple[AppEntry, ...]:
        return self._apps

    @classmethod
    def from_file(cls, path) -> tuple["AppRegistry", list[str]]:
        """apps.json을 읽는다. 잘못된 항목은 건너뛰고 경고 목록으로 돌려준다."""
        import json
        from pathlib import Path

        p = Path(path)
        if not p.exists():
            return cls(), []
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            return cls(), [f"apps.json을 읽지 못했어요: {e}"]
        items = data.get("apps") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return cls(), ['apps.json 형식 오류: {"apps": [...]} 형태여야 해요.']

        apps: list[AppEntry] = []
        warnings: list[str] = []
        for i, item in enumerate(items, 1):
            entry, problem = _parse_user_app(item, i)
            if problem:
                warnings.append(problem)
            else:
                apps.append(entry)
        return cls(apps), warnings


def _keys(app: AppEntry) -> list[str]:
    return [k for k in (normalize(a) for a in (*app.aliases, app.title, app.id)) if k]


def _str_list(value) -> list[str] | None:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return [v.strip() for v in value if v.strip()]
    return None


def _parse_user_app(item, i: int) -> tuple[AppEntry | None, str | None]:
    if not isinstance(item, dict):
        return None, f"apps.json {i}번: 항목 형식 오류"
    title = item.get("title")
    if not isinstance(title, str) or not title.strip():
        return None, f"apps.json {i}번: title이 없어요"
    title = title.strip()
    aliases = _str_list(item.get("aliases"))
    args = _str_list(item.get("args"))
    processes = _str_list(item.get("processes"))
    if aliases is None or args is None or processes is None:
        return None, f"apps.json {i}번({title}): aliases/args/processes는 문자열 목록이어야 해요"
    bad = [p for p in processes if not _SAFE_IMAGE.match(p)]
    if bad:
        return None, f"apps.json {i}번({title}): 프로세스 이름 형식 오류 {bad}"

    path, uri = item.get("path"), item.get("uri")
    launch: tuple[Launch, ...] = ()
    if isinstance(path, str) and path.strip():
        launch = (Launch(path.strip(), tuple(args)),)
    elif isinstance(uri, str) and "://" in uri:
        launch = (Launch("uri:" + uri.strip()),)
    shortcut = _str_list(item.get("shortcut")) or []
    if not launch and not shortcut:
        # 실행 방법이 없으면 별칭 이름으로 시작 메뉴를 찾는다
        shortcut = [title]
    return AppEntry(
        id=f"user:{title}", title=title, aliases=tuple(aliases), launch=launch,
        processes=tuple(processes), shortcut_names=tuple(shortcut),
    ), None
