"""频道名归一化：用于多源频道匹配的规范化 key。"""

import re
import unicodedata

_TRAD_TO_SIMP = str.maketrans({
    "鳳": "凤", "資": "资", "訊": "讯", "視": "视", "臺": "台", "頻": "频",
    "綜": "综", "聞": "闻", "體": "体", "藝": "艺", "經": "经", "濟": "济",
    "樂": "乐", "電": "电", "廣": "广", "畫": "画", "劇": "剧", "紀": "纪",
    "錄": "录", "衛": "卫", "灣": "湾", "華": "华", "無": "无", "綫": "线",
    "線": "线", "東": "东", "亞": "亚", "歐": "欧", "際": "际", "國": "国",
    "龍": "龙", "麗": "丽", "財": "财", "網": "网", "導": "导", "鄉": "乡",
    "縣": "县", "區": "区", "蘇": "苏", "魯": "鲁", "遼": "辽", "寧": "宁",
    "貴": "贵", "雲": "云", "陝": "陕", "內": "内", "藍": "蓝", "標": "标",
    "暢": "畅", "門": "门", "娛": "娱", "島": "岛", "時": "时", "語": "语",
    "書": "书", "歡": "欢", "動": "动", "夢": "梦",
})

_LATIN_QUALITY = r"(?:1080p|720p|540p|uhd|fhd|hd|sd|4k|8k)"
# 超高清 必须排在 高清/超清 之前，避免只剥掉后半段
_CJK_QUALITY = r"(?:超高清|高清|超清|标清|蓝光|原画|流畅)"
_BRACKET_QUALITY = rf"[\[(（【]\s*(?:{_LATIN_QUALITY}|bd|{_CJK_QUALITY})\s*[\])）】]"

# 首部画质标记：括号标签、独立或紧贴的画质词（后接字母/数字/+ 时不算，避免误伤 HDTV）
_LEADING_MARKER = re.compile(
    rf"^(?:{_BRACKET_QUALITY}|{_LATIN_QUALITY}(?![a-z0-9+])|{_CJK_QUALITY})\s*",
    re.IGNORECASE,
)
# 尾部画质标记：括号标签、独立或紧贴末尾的画质词
_TRAILING_MARKER = re.compile(
    rf"\s*(?:{_BRACKET_QUALITY}|{_LATIN_QUALITY}|{_CJK_QUALITY})$",
    re.IGNORECASE,
)

_KEEP_SYMBOLS = {"+", "&"}


def _strip_quality_markers(text: str) -> str:
    while True:
        stripped = _TRAILING_MARKER.sub("", _LEADING_MARKER.sub("", text))
        if stripped == text:
            return text
        text = stripped


def _strip_punctuation(text: str) -> str:
    return "".join(
        ch
        for ch in text
        if ch in _KEEP_SYMBOLS or unicodedata.category(ch)[0] not in {"P", "Z", "C", "S"}
    )


def normalize_channel_name(name: str) -> str | None:
    """返回频道名规范化 key；无效/空返回 None。"""
    text = unicodedata.normalize("NFKC", name).translate(_TRAD_TO_SIMP).casefold()
    # 交替剥离画质标记与分隔符直到不动点：保证幂等，且 "HD。"、"HD, 1080P"
    # 这类标记后跟空格/标点的情况也能处理
    while True:
        stripped = _strip_quality_markers(text)
        cleaned = _strip_punctuation(stripped)
        if cleaned == text:
            return text or None
        text = cleaned


def channel_keys(*names: str | None) -> set[str]:
    """对每个名字归一化，去空去重返回集合。"""
    keys: set[str] = set()
    for name in names:
        if not name:
            continue
        key = normalize_channel_name(name)
        if key is not None:
            keys.add(key)
    return keys
