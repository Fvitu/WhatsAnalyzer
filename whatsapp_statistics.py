import re
import json
from datetime import datetime, timedelta
from collections import Counter, defaultdict

from functools import lru_cache

try:
    import spacy  # type: ignore
except Exception:  # pragma: no cover
    spacy = None

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore
except Exception:  # pragma: no cover
    SentimentIntensityAnalyzer = None

# --- Expresiones Regulares ---
# Invisible Unicode characters that WhatsApp may insert (LTR/RTL marks,
# directional formatting, zero-width joiners, BOM, etc.).
_invisible_chars_re = re.compile(
    r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\u200b\u200c\u200d\ufeff]"
)

# Main message pattern — supports multiple WhatsApp export formats:
#   - Date separators: /  .  -
#   - 12h (AM/PM) and 24h time, optional seconds
#   - Separator: hyphen (-), en-dash (\u2013), em-dash (\u2014)
#   - Optional brackets for iOS exports: [date, time]
#   - AM/PM variants: am, PM, a.m., p. m., etc.
message_pattern = re.compile(
    r"^\[?"
    r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})"
    r",?\s+"
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp]\.?\s*[Mm]\.?)?)"
    r"(?:\]\s*[-\u2013\u2014]\s+|\]\s+|\s*[-\u2013\u2014]\s+)"
    r"(.*)$"
)


# To detect individual emojis (extended Unicode ranges)
emoji_pattern = re.compile(
    "["
    "\U0001f600-\U0001f64f"  # Emoticons (faces)
    "\U0001f300-\U0001f5ff"  # Miscellaneous symbols and pictographs
    "\U0001f680-\U0001f6ff"  # Transport and map symbols
    "\U0001f700-\U0001f77f"  # Alchemical symbols
    "\U0001f780-\U0001f7ff"  # Geometric shapes extended
    "\U0001f800-\U0001f8ff"  # Supplemental arrows-C
    "\U0001f900-\U0001f9ff"  # Supplemental symbols and pictographs (new emojis)
    "\U0001fa00-\U0001fa6f"  # Chess symbols
    "\U0001fa70-\U0001faff"  # Symbols and pictographs extended-A (emojis 2020+)
    "\U0001fb00-\U0001fbff"  # Legacy terminal symbols
    "\U0001f1e0-\U0001f1ff"  # Regional indicators (flags)
    "\U00002702-\U000027b0"  # Dingbats
    "\U000024c2-\U0001f251"  # Enclosed symbols
    "\U0001f004"  # Mahjong tile
    "\U0001f0cf"  # Joker card
    "\U00002600-\U000026ff"  # Miscellaneous symbols (sun, moon, etc.)
    "\U00002700-\U000027bf"  # Dingbats
    "\U0000fe00-\U0000fe0f"  # Variation selectors
    "\U0001f100-\U0001f1ff"  # Enclosed alphanumeric supplement
    "]",
    flags=re.UNICODE,
)

# Pattern to identify links
link_pattern = re.compile(r"https?://\S+")

_basic_word_pattern = re.compile(r"\b\w+\b", flags=re.UNICODE)
_am_pm_re = re.compile(r"([AaPp])\.?\s*([Mm])\.?\s*$")
_date_sep_trans = str.maketrans(".-", "//")


def _basic_stopwords_en():
    return {
        # Articles & Determiners
        "the",
        "a",
        "an",
        "this",
        "that",
        "these",
        "those",
        # Pronouns
        "i",
        "you",
        "he",
        "she",
        "it",
        "we",
        "they",
        "me",
        "him",
        "her",
        "us",
        "them",
        "my",
        "your",
        "his",
        "her",
        "its",
        "our",
        "their",
        "mine",
        "yours",
        "hers",
        "ours",
        "theirs",
        "myself",
        "yourself",
        "himself",
        "herself",
        "itself",
        "ourselves",
        "themselves",
        # Prepositions
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "by",
        "from",
        "of",
        "about",
        "into",
        "through",
        "during",
        "before",
        "after",
        "above",
        "below",
        "between",
        "under",
        "over",
        "out",
        "up",
        "down",
        "off",
        # Conjunctions
        "and",
        "or",
        "but",
        "nor",
        "so",
        "yet",
        "both",
        "either",
        "neither",
        "because",
        "although",
        "while",
        "if",
        "unless",
        "until",
        "when",
        "where",
        # Verbs (common/auxiliary)
        "is",
        "am",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "having",
        "do",
        "does",
        "did",
        "doing",
        "done",
        "will",
        "would",
        "shall",
        "should",
        "may",
        "might",
        "must",
        "can",
        "could",
        "get",
        "got",
        "getting",
        "goes",
        "going",
        "went",
        "gone",
        # Common adverbs
        "very",
        "really",
        "just",
        "also",
        "too",
        "only",
        "even",
        "still",
        "now",
        "then",
        "here",
        "there",
        "always",
        "never",
        "ever",
        "already",
        "again",
        "often",
        "sometimes",
        "usually",
        # Question words
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "why",
        "how",
        # Common chat words
        "yes",
        "no",
        "not",
        "ok",
        "okay",
        "yeah",
        "yea",
        "yep",
        "nope",
        "like",
        "well",
        "oh",
        "ah",
        "um",
        "uh",
        "hm",
        "hmm",
        "lol",
        "haha",
        "hahaha",
        "lmao",
        "omg",
        # Other common words
        "as",
        "than",
        "such",
        "more",
        "most",
        "some",
        "any",
        "all",
        "each",
        "other",
        "another",
        "same",
        "different",
        "own",
        "one",
        "two",
        "first",
        "last",
        "next",
        "new",
        "old",
        "good",
        "bad",
        "thing",
        "things",
        "something",
        "anything",
        "nothing",
        "everything",
        "someone",
        "anyone",
        "everyone",
        "nobody",
        "time",
        "day",
        "way",
        "lot",
        "much",
        "many",
        "few",
        "little",
        "bit",
        "want",
        "need",
        "know",
        "think",
        "see",
        "look",
        "come",
        "make",
        "take",
        "give",
        "tell",
        "say",
        "said",
        "let",
        "put",
        "try",
        "keep",
    }


def _basic_stopwords_es():
    return {
        # Articles
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "unos",
        "unas",
        "lo",
        # Contractions
        "al",
        "del",
        # Personal pronouns
        "yo",
        "tú",
        "tu",
        "él",
        "ella",
        "ello",
        "nosotros",
        "nosotras",
        "vosotros",
        "vosotras",
        "ustedes",
        "ellos",
        "ellas",
        "me",
        "te",
        "se",
        "nos",
        "os",
        "le",
        "les",
        "lo",
        "la",
        "los",
        "las",
        # Possessives
        "mi",
        "mis",
        "tu",
        "tus",
        "su",
        "sus",
        "nuestro",
        "nuestra",
        "nuestros",
        "nuestras",
        "vuestro",
        "vuestra",
        "vuestros",
        "vuestras",
        "mío",
        "mía",
        "míos",
        "mías",
        "tuyo",
        "tuya",
        "tuyos",
        "tuyas",
        "suyo",
        "suya",
        "suyos",
        "suyas",
        # Demonstratives
        "este",
        "esta",
        "estos",
        "estas",
        "esto",
        "ese",
        "esa",
        "esos",
        "esas",
        "eso",
        "aquel",
        "aquella",
        "aquellos",
        "aquellas",
        "aquello",
        # Prepositions
        "a",
        "ante",
        "bajo",
        "con",
        "contra",
        "de",
        "desde",
        "durante",
        "en",
        "entre",
        "hacia",
        "hasta",
        "mediante",
        "para",
        "por",
        "según",
        "sin",
        "sobre",
        "tras",
        # Conjunctions
        "y",
        "e",
        "o",
        "u",
        "ni",
        "que",
        "pero",
        "sino",
        "aunque",
        "porque",
        "pues",
        "como",
        "si",
        "cuando",
        "donde",
        "mientras",
        "aunque",
        # Auxiliary and common verbs
        "ser",
        "soy",
        "eres",
        "es",
        "somos",
        "sois",
        "son",
        "era",
        "eras",
        "éramos",
        "eran",
        "fue",
        "fueron",
        "sido",
        "siendo",
        "estar",
        "estoy",
        "estás",
        "está",
        "estamos",
        "estáis",
        "están",
        "estaba",
        "estuve",
        "estuvo",
        "estado",
        "estando",
        "haber",
        "he",
        "has",
        "ha",
        "hay",
        "hemos",
        "habéis",
        "han",
        "había",
        "hubo",
        "habido",
        "habiendo",
        "tener",
        "tengo",
        "tienes",
        "tiene",
        "tenemos",
        "tienen",
        "tenía",
        "tuvo",
        "tenido",
        "teniendo",
        "poder",
        "puedo",
        "puedes",
        "puede",
        "podemos",
        "pueden",
        "podía",
        "pudo",
        "podido",
        "pudiendo",
        "hacer",
        "hago",
        "haces",
        "hace",
        "hacemos",
        "hacen",
        "hacía",
        "hizo",
        "hecho",
        "haciendo",
        "ir",
        "voy",
        "vas",
        "va",
        "vamos",
        "van",
        "iba",
        "fue",
        "ido",
        "yendo",
        "decir",
        "digo",
        "dices",
        "dice",
        "decimos",
        "dicen",
        "dijo",
        "dicho",
        "ver",
        "veo",
        "ves",
        "ve",
        "vemos",
        "ven",
        "vio",
        "visto",
        "dar",
        "doy",
        "das",
        "da",
        "damos",
        "dan",
        "dio",
        "dado",
        "saber",
        "sé",
        "sabes",
        "sabe",
        "sabemos",
        "saben",
        "supo",
        "sabido",
        "querer",
        "quiero",
        "quieres",
        "quiere",
        "queremos",
        "quieren",
        "quiso",
        # Common adverbs
        "más",
        "menos",
        "muy",
        "mucho",
        "mucha",
        "muchos",
        "muchas",
        "poco",
        "poca",
        "pocos",
        "pocas",
        "tan",
        "tanto",
        "tanta",
        "tantos",
        "tantas",
        "bien",
        "mal",
        "mejor",
        "peor",
        "siempre",
        "nunca",
        "jamás",
        "ya",
        "aún",
        "todavía",
        "ahora",
        "antes",
        "después",
        "luego",
        "aquí",
        "ahí",
        "allí",
        "acá",
        "allá",
        "cerca",
        "lejos",
        "también",
        "tampoco",
        "solo",
        "sólo",
        "además",
        # Interrogatives
        "qué",
        "quién",
        "quiénes",
        "cuál",
        "cuáles",
        "cuánto",
        "cuánta",
        "cuántos",
        "cuántas",
        "cómo",
        "dónde",
        "cuándo",
        "por qué",
        # Indefinites
        "algo",
        "alguien",
        "alguno",
        "alguna",
        "algunos",
        "algunas",
        "nada",
        "nadie",
        "ninguno",
        "ninguna",
        "todo",
        "toda",
        "todos",
        "todas",
        "cada",
        "otro",
        "otra",
        "otros",
        "otras",
        "mismo",
        "misma",
        "mismos",
        "mismas",
        "uno",
        "dos",
        "tres",
        "vez",
        "veces",
        "día",
        "días",
        # Common chat words
        "sí",
        "no",
        "ok",
        "bueno",
        "buena",
        "pues",
        "vale",
        "oye",
        "mira",
        "jaja",
        "jajaja",
        "jajajaja",
        "jejeje",
        "xd",
        "xdd",
        "ay",
        "uy",
        "ah",
        "oh",
        "eh",
        "hola",
        "chao",
        "adiós",
        # Other very common words
        "cosa",
        "cosas",
        "vez",
        "veces",
        "forma",
        "manera",
        "parte",
        "tiempo",
        "año",
        "años",
        "vida",
    }


@lru_cache(maxsize=8)
def _get_spacy_nlp(lang: str):
    """Lazy-load spaCy pipelines. Returns None if spaCy (or model) isn't available."""
    if spacy is None:
        return None

    model = "en_core_web_sm" if lang == "en" else "es_core_news_sm"
    try:
        # Disable components not needed for lemmatization to keep it fast.
        return spacy.load(model, disable=["ner", "parser"])
    except Exception:
        return None


@lru_cache(maxsize=2)
def _get_vader():
    if SentimentIntensityAnalyzer is None:
        return None
    try:
        return SentimentIntensityAnalyzer()
    except Exception:
        return None


def _detect_lang_from_tokens(tokens, stop_en: set, stop_es: set) -> str:
    """Heuristic language detector from pre-tokenized lowercase words."""
    if not tokens:
        return "en"
    sample = tokens[:60]
    en_hits = sum(1 for t in sample if t in stop_en)
    es_hits = sum(1 for t in sample if t in stop_es)
    return "es" if es_hits > en_hits else "en"


def _detect_lang_fast(text: str, stop_en: set, stop_es: set) -> str:
    """Heuristic language detector: compares stopword hits for EN vs ES."""
    return _detect_lang_from_tokens(
        _basic_word_pattern.findall(text.lower())[:60], stop_en, stop_es
    )


def _normalize_text_for_nlp(text: str) -> str:
    text = text.replace("<Media omitted>", " ")
    text = link_pattern.sub(" ", text)
    return text


def _sentiment_label(compound: float) -> str:
    if compound >= 0.05:
        return "positive"
    if compound <= -0.05:
        return "negative"
    return "neutral"


# --- Funciones Auxiliares ---


@lru_cache(maxsize=8192)
def _parse_date_tuple(date_str: str):
    """Parse normalized date_str into candidate (year, month, day) tuples in m/d then d/m order."""
    parts = date_str.translate(_date_sep_trans).split("/")
    if len(parts) != 3:
        return ()
    try:
        p1, p2, y_str = parts
        a = int(p1)
        b = int(p2)
        y = int(y_str)
    except ValueError:
        return ()
    if len(y_str) == 2:
        year = 2000 + y if y < 69 else 1900 + y
    elif len(y_str) == 4:
        year = y
    else:
        return ()
    candidates = []
    if 1 <= a <= 12 and 1 <= b <= 31:
        candidates.append((year, a, b))
    if 1 <= b <= 12 and 1 <= a <= 31 and a != b:
        candidates.append((year, b, a))
    return tuple(candidates)


def parse_date(date_str, time_str):
    """
    Given a date and time string, parses it into a datetime.
    Tests both month/day/year and day/month/year, with 2 or 4 digit years.
    Supports 12h (AM/PM) and 24h formats, with or without seconds.
    """
    candidates = _parse_date_tuple(date_str)
    if not candidates:
        raise ValueError(f"Formato de fecha/hora no reconocido: '{date_str} {time_str}'")

    t = time_str.strip()
    am_pm = None
    m = _am_pm_re.search(t)
    if m:
        am_pm = m.group(1).upper()
        t = t[: m.start()].rstrip()

    t_parts = t.split(":")
    if len(t_parts) == 2:
        try:
            hour = int(t_parts[0])
            minute = int(t_parts[1])
            second = 0
        except ValueError:
            raise ValueError(f"Formato de fecha/hora no reconocido: '{date_str} {time_str}'")
    elif len(t_parts) == 3:
        try:
            hour = int(t_parts[0])
            minute = int(t_parts[1])
            second = int(t_parts[2])
        except ValueError:
            raise ValueError(f"Formato de fecha/hora no reconocido: '{date_str} {time_str}'")
    else:
        raise ValueError(f"Formato de fecha/hora no reconocido: '{date_str} {time_str}'")

    if am_pm is not None:
        if not (1 <= hour <= 12):
            raise ValueError(f"Formato de fecha/hora no reconocido: '{date_str} {time_str}'")
        if am_pm == "A":
            if hour == 12:
                hour = 0
        else:
            if hour != 12:
                hour += 12

    for year, month, day in candidates:
        try:
            return datetime(year, month, day, hour, minute, second)
        except ValueError:
            continue
    raise ValueError(f"Formato de fecha/hora no reconocido: '{date_str} {time_str}'")


_IGNORE_PATTERNS = (
    # Generic
    "null",
    # English - Encryption and privacy
    "end-to-end encrypted",
    "messages and calls are end-to-end encrypted",
    "only people in this chat can read",
    "learn more",
    "your security code with",
    "security code changed",
    "tap to learn more",
    # English - Group actions
    "created group",
    "added you",
    "added to this group",
    "removed from this group",
    "left the group",
    "changed the subject",
    "changed this group's icon",
    "changed the group description",
    "you're now an admin",
    "is no longer an admin",
    "changed their phone number",
    "deleted this message",
    "this message was deleted",
    "you deleted this message",
    "waiting for this message",
    "missed voice call",
    "missed video call",
    # Spanish - Encryption and privacy
    "cifrado de extremo a extremo",
    "los mensajes y las llamadas están cifrados",
    "solo las personas de este chat pueden leer",
    "más información",
    "tu código de seguridad con",
    "el código de seguridad cambió",
    "toca para más información",
    # Spanish - Group actions
    "creó el grupo",
    "creó este grupo",
    "te añadió",
    "te agregó",
    "añadió",
    "agregó",
    "se unió con el enlace",
    "salió del grupo",
    "abandonó el grupo",
    "eliminó a",
    "expulsó a",
    "ahora eres administrador",
    "ya no es administrador",
    "cambió el asunto",
    "cambió el icono del grupo",
    "cambió la descripción del grupo",
    "cambió su número de teléfono",
    "eliminó este mensaje",
    "eliminaste este mensaje",
    "se eliminó este mensaje",
    "esperando este mensaje",
    "llamada de voz perdida",
    "videollamada perdida",
    # Location messages
    "location:",
    "ubicación:",
    "live location",
    "ubicación en tiempo real",
    # Shared contacts
    "contact card omitted",
    "tarjeta de contacto omitida",
)
_IGNORE_RE = re.compile("|".join(re.escape(p) for p in _IGNORE_PATTERNS))


def should_ignore_message(sender, message):
    """
    Returns True if the message is a system message or not considered conversational.
    Ignores:
        - Messages whose text is "null".
        - Messages with typical system notices (encryption, group creation, etc.).
    Supports patterns in English and Spanish.
    """
    texto = message.strip().lower()
    return bool(_IGNORE_RE.search(texto))


def _parse_chat_lines(lines_iterable):
    """Parses iterables of chat lines and returns the list of messages."""
    messages = []
    current_message = None

    for line in lines_iterable:
        line = line.rstrip("\n")
        # Strip invisible Unicode characters that WhatsApp may insert
        line = _invisible_chars_re.sub("", line)
        if not line:
            continue

        match = message_pattern.match(line)
        if match:
            date_str, time_str, rest = match.groups()
            try:
                dt = parse_date(date_str, time_str)
            except ValueError:
                continue

            if ": " in rest:
                sender, message_text = rest.split(": ", 1)
            else:
                sender = None
                message_text = rest

            if should_ignore_message(sender, message_text):
                current_message = None
                continue

            current_message = {
                "datetime": dt,
                "sender": sender,
                "message": message_text,
            }
            messages.append(current_message)
        else:
            if current_message is not None:
                current_message["message"] += "\n" + line
    return messages


def parse_chat(filename):
    """
    Reads the WhatsApp file from disk and returns the list of messages.
    """
    with open(filename, encoding="utf-8") as f:
        return _parse_chat_lines(f)


def parse_chat_stream(stream):
    """Parses a chat from an already loaded file-like object in memory."""
    return _parse_chat_lines(stream)


def format_duration(td):
    """
    Formats a timedelta to show it in minutes or in hours with one decimal.
    """
    total_seconds = td.total_seconds()
    if total_seconds < 3600:
        minutos = total_seconds / 60
        return f"{minutos:.1f} min"
    else:
        horas = total_seconds / 3600
        return f"{horas:.1f} hs"


def analyze_messages(messages):
    """
    From the filtered list of messages, calculates the statistics:
        - General statistics: total messages, participants, messages per person.
        - Activity: messages per day, per hour (00 to 23), per day of the week,
                    and the most active hour, day, and person.
        - Text and Multimedia: average words per message, most used words,
                              total multimedia and links.
        - Emojis: total emojis, global emoji ranking and by person (top 10 only).
        - Conversations: starters and average conversation time (segmented with 2 hour gap).
        - Longest conversation streak (consecutive days) with start and end.
    """
    stats = {}

    # Sort messages by date to properly segment conversations
    messages = sorted(messages, key=lambda m: m["datetime"])
    total_messages = len(messages)
    stats["total_messages"] = total_messages

    participants = set()
    messages_per_person = defaultdict(int)
    words_per_person = defaultdict(int)  # Total words per person
    messages_count_person = defaultdict(int)  # For average calculation
    multimedia_count = 0
    total_emojis = 0
    total_links = 0
    words_counter_raw = Counter()
    words_counter_nlp = Counter()
    emojis_counter = Counter()
    messages_per_day = defaultdict(int)
    messages_per_hour = defaultdict(int)  # By hour (0-23)
    messages_per_weekday = defaultdict(int)
    total_words = 0

    # Emojis by person
    emojis_per_person = defaultdict(Counter)

    # Global span
    if messages:
        global_start = messages[0]["datetime"]
        global_end = messages[-1]["datetime"]
        span = global_end - global_start
    else:
        global_start = global_end = span = None

    weekdays = {
        0: "Monday",
        1: "Tuesday",
        2: "Wednesday",
        3: "Thursday",
        4: "Friday",
        5: "Saturday",
        6: "Sunday",
    }

    # --- NLP/Sentiment setup (done once; used during the main loop) ---
    stop_en = set(_basic_stopwords_en())
    stop_es = set(_basic_stopwords_es())

    if spacy is not None:
        try:
            from spacy.lang.en.stop_words import STOP_WORDS as SPACY_STOP_EN  # type: ignore

            stop_en |= set(SPACY_STOP_EN)
        except Exception:
            pass
        try:
            from spacy.lang.es.stop_words import STOP_WORDS as SPACY_STOP_ES  # type: ignore

            stop_es |= set(SPACY_STOP_ES)
        except Exception:
            pass

    nlp_en = _get_spacy_nlp("en")
    nlp_es = _get_spacy_nlp("es")
    use_spacy = (nlp_en is not None) or (nlp_es is not None)
    grouped_texts = {"en": [], "es": []} if use_spacy else None

    vader = _get_vader()
    sent_sum_by_persona = defaultdict(float)
    sent_count_by_persona = defaultdict(int)
    sent_counts_by_persona = defaultdict(
        lambda: {"positive": 0, "neutral": 0, "negative": 0}
    )
    sent_sum_by_day = defaultdict(float)
    sent_count_by_day = defaultdict(int)
    sent_global_counts = {"positive": 0, "neutral": 0, "negative": 0}
    sent_global_sum = 0.0
    sent_global_n = 0

    # Basic statistics

    for msg in messages:
        dt = msg["datetime"]
        day = dt.date().isoformat()
        messages_per_day[day] += 1
        messages_per_hour[dt.hour] += 1
        messages_per_weekday[weekdays[dt.weekday()]] += 1

        sender = msg.get("sender")
        if sender is not None:
            participants.add(sender)
            messages_per_person[sender] += 1

        raw_text = msg["message"]
        if "<Media omitted>" in raw_text:
            multimedia_count += 1
            text = raw_text.replace("<Media omitted>", "")
            text_no_media = raw_text.replace("<Media omitted>", " ")
        else:
            text = raw_text
            text_no_media = raw_text

        links = link_pattern.findall(text)
        if links:
            total_links += len(links)
            normalized = link_pattern.sub(" ", text_no_media)
        else:
            normalized = text_no_media

        if not text.isascii():
            emojis_in_msg = emoji_pattern.findall(text)
            if emojis_in_msg:
                total_emojis += len(emojis_in_msg)
                emojis_counter.update(emojis_in_msg)
                if sender is not None:
                    emojis_per_person[sender].update(emojis_in_msg)

        words = _basic_word_pattern.findall(text.lower())
        words_in_msg = len(words)
        total_words += words_in_msg
        words_counter_raw.update(words)

        if sender is not None:
            words_per_person[sender] += words_in_msg
            messages_count_person[sender] += 1

        # Lemma/stopword word frequencies
        if grouped_texts is not None:
            lang = _detect_lang_fast(normalized, stop_en, stop_es)
            grouped_texts[lang].append(normalized)
        else:
            norm_words = (
                _basic_word_pattern.findall(normalized.lower())
                if links or text_no_media != text
                else words
            )
            lang = _detect_lang_from_tokens(norm_words, stop_en, stop_es)
            primary = stop_en if lang == "en" else stop_es
            secondary = stop_es if lang == "en" else stop_en
            for w in norm_words:
                if len(w) >= 2 and not w.isdigit() and w not in primary and w not in secondary:
                    words_counter_nlp[w] += 1

        # Sentiment (VADER) in-stream
        if vader is not None and sender:
            norm_text = normalized.strip()
            if norm_text:
                compound = float(vader.polarity_scores(norm_text).get("compound", 0.0))
                label = _sentiment_label(compound)

                sent_sum_by_persona[sender] += compound
                sent_count_by_persona[sender] += 1
                sent_counts_by_persona[sender][label] += 1

                sent_sum_by_day[day] += compound
                sent_count_by_day[day] += 1

                sent_global_sum += compound
                sent_global_n += 1
                sent_global_counts[label] += 1

    avg_words = total_words / total_messages if total_messages > 0 else 0

    # --- NLP: stopwords + lemmatization (spaCy if available) ---
    def _consume_spacy_texts(nlp, texts, stop_primary: set, stop_secondary: set):
        if not texts:
            return
        if nlp is None:
            # If one language model isn't available, fallback to basic tokenization.
            for t in texts:
                for w in _basic_word_pattern.findall((t or "").lower()):
                    if len(w) < 2:
                        continue
                    if w.isdigit():
                        continue
                    if w in stop_primary or w in stop_secondary:
                        continue
                    words_counter_nlp[w] += 1
            return

        for doc in nlp.pipe(texts, batch_size=256):
            for tok in doc:
                if tok.is_space or tok.is_punct:
                    continue
                if not tok.is_alpha:
                    continue
                lemma = (tok.lemma_ or tok.text).lower().strip()
                if not lemma or lemma == "-pron-":
                    lemma = tok.text.lower().strip()
                if len(lemma) < 2:
                    continue
                if lemma in stop_primary or lemma in stop_secondary:
                    continue
                words_counter_nlp[lemma] += 1

    if grouped_texts is not None:
        # Use both stopword sets regardless of detected language for bilingual chats.
        _consume_spacy_texts(nlp_en, grouped_texts.get("en", []), stop_en, stop_es)
        _consume_spacy_texts(nlp_es, grouped_texts.get("es", []), stop_es, stop_en)

    sentiment_per_person = {}
    for person in participants:
        n = sent_count_by_persona.get(person, 0)
        avg = (sent_sum_by_persona.get(person, 0.0) / n) if n else 0.0
        counts = sent_counts_by_persona.get(
            person, {"positive": 0, "neutral": 0, "negative": 0}
        )
        sentiment_per_person[person] = {
            "promedio_compound": round(avg, 4),
            "positive": int(counts.get("positive", 0)),
            "neutral": int(counts.get("neutral", 0)),
            "negative": int(counts.get("negative", 0)),
            "total": int(n),
        }

    sentiment_per_day = {}
    for day, n in sent_count_by_day.items():
        if n:
            sentiment_per_day[day] = round(sent_sum_by_day[day] / n, 4)

    sentiment_global = {
        "promedio_compound": (
            round((sent_global_sum / sent_global_n), 4) if sent_global_n else 0.0
        ),
        "positive": int(sent_global_counts["positive"]),
        "neutral": int(sent_global_counts["neutral"]),
        "negative": int(sent_global_counts["negative"]),
        "total": int(sent_global_n),
        "engine": "vader" if vader is not None else "disabled",
        "coverage": {
            "scored_messages": int(sent_global_n),
            "total_messages": int(total_messages),
            "scored_pct": (
                round((sent_global_n / total_messages) * 100, 1)
                if total_messages
                else 0.0
            ),
        },
    }

    # Ensure keys from "00" to "23" for messages per hour
    messages_per_hour_formatted = {
        f"{h:02d}": messages_per_hour.get(h, 0) for h in range(24)
    }

    # Most active hour, day of the week, and person
    if messages_per_hour:
        most_active_hour = max(messages_per_hour, key=messages_per_hour.get)
        most_active_hour_count = messages_per_hour[most_active_hour]
    else:
        most_active_hour = None
        most_active_hour_count = 0

    if messages_per_weekday:
        most_active_weekday = max(messages_per_weekday, key=messages_per_weekday.get)
        most_active_weekday_count = messages_per_weekday[most_active_weekday]
    else:
        most_active_weekday = None
        most_active_weekday_count = 0

    if messages_per_person:
        most_active_person = max(messages_per_person, key=messages_per_person.get)
        most_active_person_count = messages_per_person[most_active_person]
    else:
        most_active_person = None
        most_active_person_count = 0

    # Conversations: segmentation using 2 hour gap
    conversations = []
    if messages:
        conv_starter = messages[0]["sender"]
        conv_start = messages[0]["datetime"]
        conv_end = messages[0]["datetime"]
        prev_dt = messages[0]["datetime"]
        for msg in messages[1:]:
            dt = msg["datetime"]
            if (dt - prev_dt) < timedelta(hours=2):
                conv_end = dt
            else:
                duration = conv_end - conv_start
                if duration.total_seconds() > 0:
                    conversations.append(
                        {
                            "start": conv_start,
                            "end": conv_end,
                            "duration": duration,
                            "starter": conv_starter,
                        }
                    )
                conv_starter = msg["sender"]
                conv_start = dt
                conv_end = dt
            prev_dt = dt
        duration = conv_end - conv_start
        if duration.total_seconds() > 0:
            conversations.append(
                {
                    "start": conv_start,
                    "end": conv_end,
                    "duration": duration,
                    "starter": conv_starter,
                }
            )

    # Only consider conversations with duration > 0
    valid_conversations = [
        c for c in conversations if c["duration"].total_seconds() > 0
    ]
    if valid_conversations:
        durations = [conv["duration"].total_seconds() for conv in valid_conversations]
        avg_seconds = sum(durations) / len(durations)
        avg_duration = format_duration(timedelta(seconds=avg_seconds))
        total_chat_hours = sum(durations) / 3600
    else:
        avg_duration = "0 min"
        total_chat_hours = 0

    # Conversation starters and percentages
    starters = Counter()
    for conv in valid_conversations:
        if conv["starter"]:
            starters[conv["starter"]] += 1
    total_conversations = len(valid_conversations)
    starters_percentages = {
        person: f"{(count / total_conversations * 100):.1f}%"
        for person, count in starters.items()
    }

    # Podium of starters (ordered from most to least)
    starters_podium = starters.most_common()

    # Calculate average response time per person
    # Only consider responses within an active conversation (gap < 2 hours)
    response_times_per_person = defaultdict(list)

    if len(messages) > 1:
        prev_msg = messages[0]
        for msg in messages[1:]:
            dt = msg["datetime"]
            prev_dt = prev_msg["datetime"]
            gap = (dt - prev_dt).total_seconds()

            # Only count as a response if:
            # 1. The gap is less than 2 hours (same conversation)
            # 2. It's from a different person (it's a response, not a continuation)
            # 3. The gap is greater than 5 seconds (avoid very quick messages)
            if gap < 7200 and gap > 5 and msg["sender"] and prev_msg["sender"]:
                if msg["sender"] != prev_msg["sender"]:
                    response_times_per_person[msg["sender"]].append(gap)

            prev_msg = msg

    # Calculate average response time per person
    avg_response_per_person = {}
    for person, times in response_times_per_person.items():
        if times:
            avg_sec = sum(times) / len(times)
            avg_response_per_person[person] = {
                "promedio_segundos": avg_sec,
                "promedio_formateado": format_duration(timedelta(seconds=avg_sec)),
                "total_respuestas": len(times),
            }

    # Calculate average words per message per person
    avg_words_per_person = {}
    for person in participants:
        if messages_count_person[person] > 0:
            avg = words_per_person[person] / messages_count_person[person]
            avg_words_per_person[person] = round(avg, 1)
        else:
            avg_words_per_person[person] = 0

    # Conversation streak: consecutive days (using toordinal)
    dates = sorted({msg["datetime"].date() for msg in messages})
    active_days = len(dates)  # Days with at least one message

    longest_streak = 0
    current_streak = 1
    streak_start = streak_end = None
    temp_start = dates[0] if dates else None
    for i in range(1, len(dates)):
        # Allow streak if the difference is 0 (same day) or 1 (next day)
        if (dates[i] - dates[i - 1]).days <= 1:
            current_streak += 1
        else:
            if current_streak > longest_streak:
                longest_streak = current_streak
                streak_start = temp_start
                streak_end = dates[i - 1]
            current_streak = 1
            temp_start = dates[i]
    if dates:
        if current_streak > longest_streak:
            longest_streak = current_streak
            streak_start = temp_start
            streak_end = dates[-1]
    if streak_start and streak_end:
        streak_days = (streak_end - streak_start).days + 1
    else:
        streak_days = 0

    # Format dates to dd-mm-yyyy for span and streak
    # Calculate total days of conversation
    total_days = (
        (global_end.date() - global_start.date()).days
        if (global_start and global_end)
        else 0
    )

    time_span = {
        "inicio": global_start.strftime("%d-%m-%Y") if global_start else None,
        "fin": global_end.strftime("%d-%m-%Y") if global_end else None,
        "duration": str(span) if span else None,
        "total_dias": total_days,
    }
    conversation_streak = {
        "streak_days": streak_days,
        "start": streak_start.strftime("%d-%m-%Y") if streak_start else None,
        "end": streak_end.strftime("%d-%m-%Y") if streak_end else None,
    }

    # Final assembly of statistics grouped by categories
    stats_final = {
        # General statistics
        "total_mensajes": stats["total_messages"],
        "participantes": list(participants),
        "mensajes_por_persona": dict(messages_per_person),
        "most_active_person": {
            "person": most_active_person,
            "count": most_active_person_count,
        },
        # Activity
        "mensajes_por_dia": dict(messages_per_day),
        "mensajes_por_hora": messages_per_hour_formatted,
        "most_active_weekday": {
            "weekday": most_active_weekday,
            "count": most_active_weekday_count,
        },
        "mensajes_promedio_por_dia": (
            total_messages / ((global_end.date() - global_start.date()).days + 1)
            if (global_start and global_end)
            else 0
        ),
        "dias_activos": active_days,  # Days with at least one message
        # Text and Multimedia
        "avg_words_per_message": avg_words,
        "palabras_promedio_por_persona": avg_words_per_person,
        # Keep both raw and NLP-cleaned variants. Frontend can prefer NLP.
        "most_used_words_raw": words_counter_raw.most_common(10),
        "palabras_mas_utilizadas_nlp": words_counter_nlp.most_common(50),
        # Backward-compatible key (now returns NLP-cleaned words)
        "palabras_mas_utilizadas": (
            words_counter_nlp.most_common(10)
            if words_counter_nlp
            else words_counter_raw.most_common(10)
        ),
        "total_multimedia": multimedia_count,
        "total_links": total_links,
        # Sentiment
        "sentimiento_por_persona": sentiment_per_person,
        "sentimiento_por_dia": sentiment_per_day,
        "sentimiento_global": sentiment_global,
        # Emojis
        "total_emojis": total_emojis,
        "emojis_mas_utilizados": emojis_counter.most_common(10),
        "emojis_por_persona": {
            person: counter.most_common(10)
            for person, counter in emojis_per_person.items()
        },
        # Conversations
        "iniciadores_de_conversacion": {
            "starters": dict(starters),
            "porcentajes": starters_percentages,
            "total_conversations": total_conversations,
            "podio": starters_podium,
        },
        "avg_conversation_time": avg_duration,
        "tiempo_respuesta_por_persona": avg_response_per_person,
        "horas_totales_chat": round(total_chat_hours, 1),
        "lapso_tiempo": time_span,
        "conversation_streak": conversation_streak,
        # NLP/Analysis metadata - reports which features are active
        "nlp_info": {
            "spacy_available": spacy is not None,
            "spacy_en_model": nlp_en is not None,
            "spacy_es_model": nlp_es is not None,
            "lemmatization_active": use_spacy,
            "stopwords_en_count": len(stop_en),
            "stopwords_es_count": len(stop_es),
            "sentiment_engine": "vader" if vader is not None else "disabled",
            "sentiment_available": vader is not None,
            "words_processed_nlp": sum(words_counter_nlp.values()),
            "words_processed_raw": sum(words_counter_raw.values()),
        },
    }

    return stats_final


def process_chat(input_file, output_file):
    """
    Processes the exported WhatsApp chat (.txt file) and exports the statistics in JSON format.

    Parameters:
        input_file: path to the chat file.
        output_file: output path for the resulting JSON.
    """
    messages = parse_chat(input_file)
    stats = analyze_messages(messages)
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=4)
    print(f"Statistics exported to {output_file}")
