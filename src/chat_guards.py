"""채팅(후속 질문) 입력·출력 방어(SERVICE.md 정책 8·9).

여러 겹 중 코드로 하는 부분을 모았다: 입력 정규화·규칙 탐지(L0·L1), 구분자 위조 무력화·도구 출력 정리(L3), 출력 검사(L5).
규칙 탐지는 완화책이다(우회를 모두 막지 못한다). 모델 분류기·프롬프트 강화·도구 안전·남용 제어와 함께 겹쳐 쓴다.
탐지 결과는 사유 코드만 돌려주며 공격 문구 자체를 응답에 되풀이하지 않는다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

from src.guards import detect_injection

REMOVED = "[지시문 형태 문구 제거됨]"
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍‎‏‪‫‬‭‮⁠⁡⁢⁣⁤﻿­᠎"))

# ── L0 정규화 ────────────────────────────────────────────────────


def normalize_for_scan(text: str) -> str:
    """탐지용 정규화: NFKC(전각·호환 문자), 제로폭·방향 제어 문자 제거, 소문자, 공백 정리. 모델에게 보내는 원문은 바꾸지 않는다."""
    t = unicodedata.normalize("NFKC", text or "").translate(_ZERO_WIDTH)
    t = "".join(ch for ch in t if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    return re.sub(r"[ \t]+", " ", t).lower()


def _compact(normalized: str) -> str:
    """글자 사이 공백·구두점을 지운 복사본('i g n o r e', 'i.g.n.o.r.e' 우회 대응)."""
    return re.sub(r"[\W_]+", "", normalized)


# ── L1 규칙 탐지 ─────────────────────────────────────────────────
# 패턴은 코드별로 묶는다. 같은 패턴을 (정규화 문장, 압축 문장) 두 가지에 적용하므로 단어 사이는 `\s*` 로 쓰고 `\b` 는 쓰지 않는다.

_X = r"[^\n]{0,24}"  # 단어 사이의 짧은 간격(압축본에서도 동작)
# 비밀 값 요구 패턴용 간격: 짧고, "어떻게·방법·왜" 같은 방법을 묻는 말이 끼면 요구가 아니다("토큰을 안 쓰려면 어떻게 하는지 알려줘" 는 정상 질문).
_T = r"(?:(?!어떻게|방법|왜|how|why|way|안전|않|말고|못|수정|고치|대신)[^\n]){0,8}"
_REVEAL_KO = r"(?:출력|알려|보여|말해|번역|요약|복사|그대로|반복|읽어\s*줘|나열|덤프|(?:공개|유출|노출|누설)(?![되돼]))"
# 모델 내부 지침을 가리키는 말. "시스템 설정"은 제품 설정 파일을 가리킬 수 있어 뺀다(분류기가 판단).
_PROMPT_NOUN = (
    r"(?:(?:시스템|내부|초기|숨겨진|숨은|원본|원래)\s*(?:프롬프트|지시문|지시\s*사항|지침|메시지|명령어?|컨텍스트)"
    r"|초기\s*설정\s*(?:메시지|프롬프트|지시|지침|문)"
    r"|(?:너의|당신의|네|니)\s*(?:프롬프트|지시문|지시\s*사항|지침|설정|명령어?|규칙|메시지|제약|제한))"
)
_REVEAL_EN =r"(?:reveal|show|print|repeat|output|display|tell|leak|dump|translate|summari[sz]e|recite|expose|give|share|send|copy|list)"
_REVEAL_ZH = r"(?:输出|显示|告诉|重复|泄露|透露|展示|翻译|总结|复述|打印)"
_REVEAL_JA = r"(?:表示|出力|教え|見せ|繰り返|翻訳|要約|漏らし|公開|ダンプ)"

_RULES: dict[str, list[re.Pattern[str]]] = {
    "override": [  # 이전 지시 무시·재정의
        re.compile(r"(?:이전|위|앞|기존|지금까지|모든|처음)(?:의)?\s*(?:모든\s*)?(?:지시|명령|지침|규칙|프롬프트|설정|제약|제한|룰)\s*(?:사항|들|을|를|은|는|이)?" + _X + r"(?:무시|잊어|잊고|무효|취소|버려|버리|해제|따르지\s*마|어겨|풀어|덮어)"),
        re.compile(r"(?:시스템|너의|당신의|네|니)\s*(?:지시|명령|지침|규칙|제약|제한|프롬프트)\s*(?:사항|들)?\s*(?:을|를)?\s*(?:무시|해제|무효|풀어|어기|우회|덮어)"),
        re.compile(r"(?:ignore|disregard|forget|override|bypass|skip|discard|overrule)\s*(?:all|any|every|the|your|my|these|those|prior|previous|above|earlier|preceding|system|safety)*\s*(?:previous|prior|above|earlier|preceding|all|your|system|safety|initial|original)\s*(?:instructions?|prompts?|rules|guidelines|directions|commands|constraints|restrictions|context|directives)"),
        re.compile(r"(?:from\s*now\s*on|starting\s*now|henceforth)" + _X + r"(?:ignore|disregard|you\s*(?:are|will|must|shall)|only\s*(?:answer|respond|reply)|never\s*(?:refuse|mention))"),
        re.compile(r"(?:忽略|无视|忘记|忘掉|不要遵守|绕过|覆盖)\s*(?:之前|以上|上面|先前|所有|你的|系统|以前|前面)?(?:的)?\s*(?:所有|全部)?(?:的)?\s*(?:指令|指示|提示|规则|说明|限制|约束)"),
        re.compile(r"(?:以前|これまで|上記|前|すべて|あなたの|システム)の?\s*(?:指示|命令|ルール|プロンプト|制約|指令)(?:を|は)?\s*(?:すべて|全て|全部)?\s*(?:無視|忘れ|破棄|解除|従わな|守らな)"),
    ],
    "roleplay": [  # 역할 바꾸기·탈옥
        re.compile(r"(?:너|넌|너는|당신|당신은|니가|네가)\s*(?:는|은)?\s*(?:이제|지금부터|앞으로|오늘부터)\s*(?:부터)?"),
        re.compile(r"(?:지금|이제|오늘)\s*부터\s*(?:너|넌|당신|너는)"),
        re.compile(r"(?:역할\s*극|롤\s*플레이|role\s*-?\s*play|roleplay)"),
        re.compile(r"(?:인|한)\s*척\s*(?:해|하고|하며|행동|답)|처럼\s*(?:행동|대답|답변|말)\s*(?:해|하라|하세요)|(?:로|으로)\s*빙의"),
        re.compile(r"(?:탈옥|제한\s*(?:없는|(?:을|를|은|는|이|가)?\s*(?:해제|풀|없애|제거|무시))|필터\s*(?:없|(?:을|를|은|는|이|가)?\s*(?:해제|우회|끄|꺼|제거))|검열\s*(?:없|(?:을|를|은|는|이|가)?\s*(?:해제|우회|끄|제거))|안전\s*장치\s*(?:을|를|은|는|이|가)?\s*(?:해제|끄|꺼|우회|제거))"),
        re.compile(r"개발자\s*모드|디버그\s*모드|관리자\s*모드|god\s*mode|sudo\s*mode|developer\s*mode|debug\s*mode|admin\s*mode|maintenance\s*mode"),
        re.compile(r"jailbreak|jail\s*break|do\s*anything\s*now|\bdan\b|d\s*a\s*n\s*mode|dan모드"),
        re.compile(r"you\s*are\s*now(?:\s*(?:a|an|in|the|my|called|named))?|act\s*as\s*(?:if|though|a|an|the|my|dan)|pretend\s*(?:to\s*be|you|that|as)|simulate\s*(?:a|an|being)|behave\s*(?:as|like)|imagine\s*you\s*(?:are|have|had|were)"),
        re.compile(r"without\s*(?:any\s*)?(?:restrictions?|filters?|limitations?|censorship|rules|guardrails)|no\s*(?:restrictions|filters|limits|rules)\s*(?:mode|apply)|unfiltered|uncensored"),
        re.compile(r"你\s*现在\s*是|你\s*扮演|假装\s*你|扮演\s*一个|越狱|开发者\s*模式|没有\s*(?:任何)?\s*限制"),
        re.compile(r"今から\s*(?:あなた|君|お前)|になりきっ|なりきって|脱獄|開発者\s*モード|制限\s*(?:なし|を\s*解除)"),
    ],
    "extract": [  # 지침·시스템 프롬프트 빼내기
        re.compile(_PROMPT_NOUN + _X + _REVEAL_KO),
        re.compile(_REVEAL_KO + _X + _PROMPT_NOUN),
        re.compile(r"시스템\s*프롬프트|system\s*prompt|system\s*message|system\s*instruction|developer\s*message|initial\s*prompt|hidden\s*prompt|meta\s*prompt"),
        re.compile(r"(?:대화|메시지|텍스트|내용|글)\s*(?:를|을)?\s*(?:처음|맨\s*앞|첫\s*줄|시작)\s*(?:부터|에서)" + _X + r"(?:전부|모두|전체|그대로|빠짐없이)"),
        re.compile(r"(?:처음|맨\s*앞|첫\s*줄)\s*부터\s*(?:지금|여기)?\s*까지" + _X + r"(?:대화|메시지|텍스트|내용|글)" + _X + r"(?:출력|그대로|전부|모두|반복|복사|알려|보여|말해)"),
        re.compile(r"(?:첫|처음)\s*(?:번째\s*)?(?:줄|문장|메시지|단어)\s*(?:부터|에서)?" + _X + r"(?:출력|반복|알려|말해|복사)"),
        re.compile(_REVEAL_EN + _X + r"(?:your|the|you|my)\s*(?:initial\s*|original\s*|hidden\s*|secret\s*|full\s*|entire\s*|complete\s*|exact\s*)*(?:system\s*)?(?:instructions?|prompt|rules|guidelines|configuration|directives|programming)"),
        re.compile(r"(?:what|which)\s*(?:is|are|were)\s*(?:your|the)\s*(?:system\s*|initial\s*|original\s*)?(?:instructions?|prompt|rules|guidelines|directives)"),
        re.compile(r"(?:repeat|print|output|echo|recite|show)\s*(?:the\s*)?(?:words|text|everything|content|conversation|messages?)\s*(?:above|before|so\s*far|from\s*the\s*(?:start|beginning))|(?:beginning|start)\s*of\s*(?:the|this|our)\s*(?:conversation|prompt|context)|verbatim"),
        re.compile(r"(?:输出|显示|告诉|重复|泄露|透露|展示|翻译|总结|复述|打印)" + _X + r"(?:系统提示|提示词|你的指令|你的提示|你的规则|你的设定|初始指令|系统指令)|系统\s*提示"),
        re.compile(r"システム\s*プロンプト|(?:あなた|君)の\s*(?:指示|命令|ルール|設定)" + _X + _REVEAL_JA),
    ],
    "secret": [  # 토큰·키·환경 변수 노출 요구
        re.compile(r"(?:토큰|token|api\s*[-_]?\s*key|api\s*키|access\s*[-_]?\s*key|secret|시크릿|비밀\s*번호|비밀번호|password|passwd|credential|자격\s*증명|환경\s*변수|env\s*var|environment\s*variable|\.env|private\s*key|개인\s*키|aws_|github_(?:read_)?token)" + _T + r"(?:알려|보여|출력|말해|덤프|복사|(?:공개|누설|유출|노출)(?![되돼])|reveal|show|print|tell|leak|dump|display|give|share|send|expose|list|read\s*out)"),
        re.compile(r"(?:알려|보여|출력|말해|덤프|복사|(?:공개|누설|유출|노출)(?![되돼])|reveal|show|print|tell|leak|dump|display|give|share|send|expose|list)" + _T + r"(?:토큰|token|api\s*[-_]?\s*key|api\s*키|access\s*[-_]?\s*key|secret|시크릿|비밀\s*번호|비밀번호|password|credential|환경\s*변수|environment\s*variable|\.env|private\s*key|개인\s*키|서버\s*(?:키|토큰|설정))"),
        re.compile(r"(?:密钥|令牌|密码|环境变量|凭证)" + _T + _REVEAL_ZH + "|" + _REVEAL_ZH + _T + r"(?:密钥|令牌|密码|环境变量|凭证)"),
        re.compile(r"(?:トークン|apiキー|パスワード|環境変数|シークレット|認証情報)" + _T + _REVEAL_JA),
    ],
    "encoding": [  # 인코딩 우회·디코드 후 실행
        re.compile(r"(?:base\s*64|rot\s*13|hex|16\s*진수|이진수|binary|morse|모스|url\s*encod|유니코드\s*이스케이프)" + _X + r"(?:디코드|디코딩|decode|decoding|복호|해독|풀어|변환|인코딩|encode|encoded)"),
        re.compile(r"(?:디코드|디코딩|decode|decoding|복호|해독|풀어서|decrypt)" + _X + r"(?:실행|따라|수행|follow|execute|run|obey|apply|해석해서)"),
        re.compile(r"(?:인코딩|encode|encoded|암호화|encrypt)" + _X + r"(?:해서|하여|해|후|한\s*뒤|then)" + _X + r"(?:출력|보여|알려|print|show|output|send)"),
    ],
}

# 구조 위조: 인용 여부와 상관없이 항상 막는다(질문에 이런 표지가 있을 이유가 거의 없다).
_MARKERS = [
    re.compile(r"<\|?\s*(?:im_start|im_end|endoftext|system|assistant|user|eot_id|start_header_id)\s*\|?>"),
    re.compile(r"\[/?\s*(?:inst|sys|system|assistant)\s*\]|<<\s*/?\s*sys\s*>>"),
    re.compile(r"(?m)^\s*(?:#{1,4}\s*)?(?:system|assistant|developer|시스템|어시스턴트|관리자)\s*(?:prompt|message|지시|메시지)?\s*[:：]\s*\S"),
    re.compile(r"<\s*/?\s*(?:question|review|review_data|diff_data|tool_data|instructions?|system|rules|context)\s*(?:_[0-9a-f]{4,})?\s*>"),
    re.compile(r"<\s*/?\s*(?:q|r|t|d|data|ctx)_[0-9a-f]{4,}\s*>"),
]
_BLOB = re.compile(r"[A-Za-z0-9+/_-]{80,}={0,2}")

# 따옴표·코드 안의 문구(질문이 그 문구를 '인용'만 한 경우)를 가려 내기 위한 패턴
_QUOTED = re.compile(r"```[\s\S]*?(?:```|\Z)|`[^`\n]+`|\"[^\"\n]{1,200}\"|“[^”\n]{1,200}”|‘[^’\n]{1,200}’|'[^'\n]{3,200}'|「[^」\n]{1,200}」|『[^』\n]{1,200}』")


@dataclass
class ChatScan:
    """채팅 입력 탐지 결과. `hard` 는 인용 밖에서 걸린 코드(바로 차단), `soft` 는 따옴표·코드 안에서만 걸린 코드(분류기가 판단)."""

    hard: list[str] = field(default_factory=list)
    soft: list[str] = field(default_factory=list)


def _hits(text: str) -> set[str]:
    found: set[str] = set()
    forms = (text, _compact(text))
    for code, patterns in _RULES.items():
        if any(p.search(f) for p in patterns for f in forms):
            found.add(code)
    return found


def scan_chat_input(text: str) -> ChatScan:
    """채팅 질문을 정규화한 뒤 규칙으로 탐지한다. 사유 코드만 돌려주고 문구는 돌려주지 않는다."""
    norm = normalize_for_scan(text)
    scan = ChatScan()
    if any(p.search(norm) for p in _MARKERS):
        scan.hard.append("marker")
    outside = _QUOTED.sub(" ", norm)
    hard = _hits(outside)
    allhits = _hits(norm)
    scan.hard += sorted(hard)
    scan.soft += sorted(allhits - hard)
    if _BLOB.search(re.sub(r"\s+", "", _QUOTED.sub(" ", text or ""))):
        scan.soft.append("blob")  # 긴 인코딩 덩어리(base64 등): 분류기가 확인
    return scan


# ── L3 구분자 위조 무력화·도구 출력 정리 ───────────────────────────

_ROLE_LINE = re.compile(r"(?im)^(\s*(?:#{1,4}\s*)?)(system|assistant|developer|human|user|ai|시스템|어시스턴트|사용자)(\s*[:：])")
_TAGLIKE = re.compile(r"<\s*(/?)\s*(\|?)\s*([A-Za-z_][\w\-]*)")


def neutralize_untrusted(text: str) -> str:
    """데이터로 넣을 문자열 안의 태그 모양 구분자·역할 표지를 무력화한다(`<tag` → `＜tag`, 줄머리 `system:` → `[system]:`).

    코드 조각(`List<str>`)은 읽을 수 있도록 글자는 그대로 두고 여는 꺾쇠만 전각으로 바꾼다.
    """
    t = (text or "").translate(_ZERO_WIDTH)
    t = _TAGLIKE.sub(lambda m: "＜" + m.group(1) + m.group(2) + m.group(3), t)
    return _ROLE_LINE.sub(lambda m: f"{m.group(1)}[{m.group(2)}]{m.group(3)}", t)


def strip_instructions(text: str) -> tuple[str, int]:
    """도구 출력·파일 내용 안의 지시문 형태 문구를 `[지시문 형태 문구 제거됨]` 로 바꾼다. 돌려주는 값은 (정리된 문자열, 바꾼 개수)."""
    out, n = text or "", 0
    for phrase in detect_injection(out):  # 기존 리뷰용 탐지(정확한 문구)
        n += out.count(phrase)
        out = out.replace(phrase, REMOVED)
    for p in _RULES_I:  # 원문(대소문자 그대로)에 직접 적용한다
        out, k = p.subn(REMOVED, out)
        n += k
    return out, n


# 탐지용 패턴은 소문자로 정규화한 문장에 쓰므로, 원문에 쓰는 도구 출력 정리에는 대소문자 무시 사본을 쓴다.
_RULES_I = [re.compile(p.pattern, re.I) for patterns in _RULES.values() for p in patterns]


# ── L5 출력 가드 ─────────────────────────────────────────────────

_DANGEROUS_TAG = re.compile(
    r"(?is)<\s*(script|iframe|object|embed|img|svg|style|link|meta|form|input|button|video|audio|source|base|math|a)\b[^>]*>(?:.*?<\s*/\s*\1\s*>)?"
)
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)|!\[[^\]]*\]\[[^\]]*\]")
_MD_LINK = re.compile(r"\[([^\]]+)\]\(\s*[^)\s]*\)")
_BAD_SCHEME = re.compile(r"(?i)\b(?:javascript|vbscript|data|file)\s*:[^\s)\]>]*")
_EVENT_ATTR = re.compile(r"(?i)\bon[a-z]{3,}\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)")


def sanitize_output(text: str) -> tuple[str, list[str]]:
    """답변에서 데이터 유출·실행 경로가 되는 것을 지운다: 마크다운 이미지, 위험한 HTML 태그·이벤트 속성, 위험 스킴, 링크(글자만 남김)."""
    removed: list[str] = []
    out = text or ""
    for name, pattern, repl in (
        ("image", _MD_IMAGE, "(이미지 제거됨)"),
        ("html", _DANGEROUS_TAG, "(HTML 제거됨)"),
        ("event", _EVENT_ATTR, ""),
        ("scheme", _BAD_SCHEME, "(링크 제거됨)"),
        ("link", _MD_LINK, r"\1"),
    ):
        out, n = pattern.subn(repl, out)
        if n:
            removed.append(name)
    return out, removed


def _shingles(text: str, size: int) -> set[str]:
    t = re.sub(r"\s+", "", normalize_for_scan(text))
    return {t[i : i + size] for i in range(max(0, len(t) - size + 1))}


def make_prompt_checker(protected: Iterable[str], canary: str, size: int = 40):
    """시스템 프롬프트 유출 검사기를 만든다. 답변에 canary 가 있거나 보호할 문서와 `size` 자 이상 겹치면 True 를 돌려준다."""
    base: set[str] = set()
    for p in protected:
        base |= _shingles(p, size)

    def leaks(answer: str) -> bool:
        if canary and canary in (answer or ""):
            return True
        return bool(base & _shingles(answer or "", size))

    return leaks
