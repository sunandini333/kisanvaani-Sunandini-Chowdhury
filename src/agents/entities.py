"""
agents/entities.py — deterministic, multilingual entity and cue extraction.

Matching rules (same idea as knowledge_store._contains):
  * Latin terms match whole words, with an optional plural s/es ("onions", "acres").
  * Indic terms match as a PREFIX of any word, because inflections are glued to the stem
    (कांद्याला, कांद्यावर -> कांद; ஈரோட்டில் -> ஈரோட). Multi-word terms match as substrings.
Every lexicon below is data, not logic: adding a word for a new dialect is a one-line change.
Terms in the glossary (structured/glossary.csv) are included verbatim.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

from src import data_hygiene as dh

_WORD = re.compile(r"[\wऀ-ൿ]+")


def normalise(text: str) -> str:
    return dh.normalise_text(text or "")


def _tokens(norm: str) -> list[str]:
    return _WORD.findall(norm)


def term_in(norm: str, tokens: list[str], term: str) -> bool:
    """A leading '=' means exact token only (e.g. '=बीमा' must not fire on 'बीमारी')."""
    exact = term.startswith("=")
    t = normalise(term[1:] if exact else term)
    if not t:
        return False
    if exact:
        return t in tokens
    if t.isascii():
        if " " in t or not t.isalnum() or len(t) <= 2:
            return re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", norm) is not None
        return re.search(rf"(?<![a-z0-9]){re.escape(t)}(?:s|es)?(?![a-z0-9])", norm) is not None
    if " " in t:
        return t in norm
    return any(tok.startswith(t) for tok in tokens)


def any_term(norm: str, tokens: list[str], terms) -> bool:
    return any(term_in(norm, tokens, t) for t in terms)


def first_match(norm: str, tokens: list[str], lexicon: dict[str, list[str]]) -> list[str]:
    """Canonical keys whose terms occur, in lexicon order."""
    return [key for key, terms in lexicon.items() if any_term(norm, tokens, terms)]


# ---------------------------------------------------------------------------
# Lexicons
# ---------------------------------------------------------------------------

COMMODITIES: dict[str, list[str]] = {
    "soybean": ["soybean", "soyabean", "soya", "सोयाबीन", "सोयाबिन", "சோயாபீன்", "సోయాబీన్"],
    "onion": ["onion", "pyaz", "pyaaz", "kanda", "प्याज", "कांदा", "कांद", "வெங்காய", "ఉల్లి"],
    "cotton": ["cotton", "kapas", "कपास", "कापूस", "कापस", "कपाशी", "పత్తి", "பருத்தி"],
    "paddy": ["paddy", "rice", "dhan", "धान", "भात", "நெல்", "వడ్ల", "వడ్లు", "వరి"],
    "wheat": ["wheat", "gehu", "gehun", "गेहूं", "गेहूँ", "गहू", "கோதுமை", "గోధుమ"],
    "gram": ["chana", "chickpea", "चना", "हरभरा", "శనగ", "கொண்டைக்கடலை"],
    "turmeric": ["turmeric", "haldi", "हल्दी", "हळद", "மஞ்சள்", "పసుపు"],
    "groundnut": ["groundnut", "peanut", "moongphali", "मूंगफली", "शेंगदाणा", "வேர்க்கடலை",
                  "நிலக்கடலை", "వేరుశెనగ"],
    "chilli": ["chilli", "chili", "mirchi", "मिर्च", "मिरची", "மிளகாய்", "మిరప", "మిర్చి"],
}
# "gram" in English is also a weight unit: only count it when no number precedes it.
_GRAM_CROP = re.compile(r"(?<![\d.]\s)(?<![\d.])\bgram\b(?!\s*(per|/))", re.I)

# Canonical place names as they appear in the tables; districts are resolved from the tables.
PLACES: dict[str, list[str]] = {
    "Indore": ["indore", "इंदौर", "इन्दौर"],
    "Ujjain": ["ujjain", "उज्जैन"],
    "Lasalgaon": ["lasalgaon", "लासलगाव", "लासलगांव"],
    "Pimpalgaon": ["pimpalgaon", "पिंपळगाव", "पिंपलगांव"],
    "Niphad": ["niphad", "निफाड"],
    "Nashik": ["nashik", "नाशिक"],
    "Jalgaon": ["jalgaon", "जळगाव", "जलगांव"],
    "Warangal": ["warangal", "వరంగల్"],
    "Nalgonda": ["nalgonda", "నల్గొండ", "నల్లగొండ"],
    "Miryalaguda": ["miryalaguda", "మిర్యాలగూడ"],
    "Thanjavur": ["thanjavur", "தஞ்சாவூர்", "தஞ்சை"],
    "Erode": ["erode", "ஈரோடு", "ஈரோட"],
    "Orathanadu": ["orathanadu", "ஒரத்தநாடு"],
    "Kumbakonam": ["kumbakonam", "கும்பகோணம்"],
    "Gobichettipalayam": ["gobichettipalayam", "gobi", "கோபிசெட்டிபாளையம்"],
    "Bhavani": ["bhavani", "பவானி"],
    "Sanwer": ["sanwer", "सांवेर", "सांवेर"],
    "Depalpur": ["depalpur", "देपालपुर"],
    "Tarana": ["tarana", "तराना"],
    "Mahidpur": ["mahidpur", "महिदपुर"],
    "Chopda": ["chopda", "चोपडा"],
    "Yawal": ["yawal", "यावल"],
    "Hanamkonda": ["hanamkonda", "హనుమకొండ", "హన్మకొండ"],
    "Parkal": ["parkal", "పరకాల"],
    "Devarakonda": ["devarakonda", "దేవరకొండ"],
    "Pimpalgaon Baswant": [],
}

# Depot inventory items (item_id from depot_inventory.csv).
ITEMS: dict[str, list[str]] = {
    "I01": ["urea", "यूरिया", "युरिया", "யூரியா", "యూరియా"],
    "I02": ["dap", "डीएपी", "டிஏபி", "డీఏపీ"],
    "I03": ["mop", "potash", "पोटाश"],
    "I04": ["npk", "10-26-26"],
    "I09": ["florimectin"],
    "I10": ["quinathrin"],
    "I11": ["tebucarb"],
    "I12": ["pheromone", "फेरोमोन", "ఫెరోమోన్", "பெரோமோன்"],
    "I13": ["sprayer", "स्प्रेयर", "pump", "पंप"],
    "I14": ["trichoderma", "ट्राइकोडर्मा"],
    "I15": ["zinc", "जिंक", "झिंक"],
}
SEED_TERMS = ["seed", "beej", "बीज", "बियाणे", "बियाण", "విత్తన", "விதை"]
SEED_ITEMS = {"soybean": "I05", "cotton": "I06", "paddy": "I07", "onion": "I08"}

# Pest / disease -> (dose_limits target, default crop, local trigger words).
TARGETS: dict[str, dict] = {
    "rust": {"crop": "soybean",
             "terms": ["rust", "gerua", "गेरुआ", "துரு நோய்", "துரு", "తుప్పు", "पाउडर", "powder",
                       "pustule"]},
    "pink bollworm": {"crop": "cotton",
                      "terms": ["pink bollworm", "bollworm", "gulabi sundi", "गुलाबी सुंडी", "सुंडी",
                                "sundi", "bond ali", "बोंड अळी", "गुलाबी रंगु", "గులాబీ రంగు పురుగు",
                                "gulabi rangu purugu", "இளஞ்சிவப்பு காய்ப்புழு"]},
    "whitefly": {"crop": "cotton",
                 "terms": ["whitefly", "white fly", "safed makkhi", "सफ़ेद मक्खी", "सफेद मक्खी",
                           "తెల్లదోమ", "telladoma", "வெள்ளை ஈ", "पांढरी माशी"]},
    "brown planthopper": {"crop": "paddy",
                          "terms": ["brown planthopper", "planthopper", "bph", "புகையான்",
                                    "pugaiyaan", "hopper"]},
    "blast": {"crop": "paddy", "terms": ["blast", "குலை நோய்", "kulai noi", "అగ్గి తెగులు"]},
    "girdle beetle": {"crop": "soybean", "terms": ["girdle beetle", "चक्र भृंग", "chakra bhrung"]},
    "stem fly": {"crop": "soybean", "terms": ["stem fly", "तना मक्खी", "tana makkhi"]},
    "thrips": {"crop": "onion", "terms": ["thrips", "फुलकिडे", "phulkide"]},
    "purple blotch": {"crop": "onion", "terms": ["purple blotch", "करपा", "karpa"]},
    "sheath blight": {"crop": "paddy", "terms": ["sheath blight"]},
    "yellow mosaic": {"crop": "soybean",
                      "terms": ["yellow mosaic", "पीला मोज़ेक", "पीला मोजेक", "peela mosaic"]},
}

CUES: dict[str, list[str]] = {
    "price": ["price", "rate", "bhav", "भाव", "प्राइस", "रेट", "दाम", "ధర", "விலை", "mandi", "मंडी", "market",
              "మార్కెట్", "சந்தை", "बाजार", "बाजार भाव", "बाजार दर", "किंमत", "किंमत किती", "किंमत किती आहे",
              "किंमत किती आहे आज", "किंमत किती आहे आज बाजार", "किंमत किती आहे आज बाजार भाव", "किंमत किती आहे आज बाजार दर", "किंमत किती आहे आज बाजार भाव किती"],
    "procurement": ["procurement", "msp", "support price", "खरीद दर", "समर्थन मूल्य", "kharid",
                    "खरेदी दर"],
    "sell": ["sell", "बेच", "बेचू", "विकू", "विका", "అమ్మ", "விற்"],
    "store": ["store", "storage", "रखूं", "ठेवू", "ठेवायला", "शीतगृह", "నిల్వ", "சேமி"],
    "order": ["order", "ऑर्डर", "आर्डर", "ఆర్డర్", "ஆர்டர்", "delivered", "delivery", "डिलीवरी"],
    "stock": ["stock", "स्टॉक", "ஸ்டாக்", "స్టాక్", "available", "उपलब्ध", "depot", "डिपो", "डेपो",
              "டிப்போ", "డిపో", "कब तक आ"],
    "cold_storage": ["cold storage", "cold store", "शीतगृह", "कोल्ड स्टोरेज", "शीत भंडार",
                     "குளிர்பதன", "కోల్డ్ స్టోరేజ్", "శీతల గిడ్డంగి", "warehouse", "godown", "गोदाम"],
    "booking": ["book", "booking", "reserve", "बुक", "బుక్", "புக்"],
    "loan": ["loan", "लोन", "कर्ज", "किस्त", "kisht", "kcc", "केसीसी", "రుణం", "రుణ", "கடன்",
             "தவணை", "हप्ता", "emi", "instalment", "installment", "overdue", "వాయిదా",
             "बकाया", "interest", "ब्याज", "व्याज", "వడ్డీ", "வட்டி"],
    "interest": ["interest", "ब्याज", "व्याज", "వడ్డీ", "வட்டி"],
    "account": ["account", "balance", "खाते", "खाता", "khata", "ledger", "शिल्लक", "கணக்கு",
                "ఖాతా", "सोसाइटी से"],
    "debit": ["=कट", "=कटे", "=कटा", "debit", "deduct", "कापले", "कटौती"],
    "insurance": ["insurance", "claim", "=बीमा", "=बीमे", "बीमा दावा", "विमा", "विम्या", "दावा", "दाव", "காப்பீ",
                  "క్లెయిమ్", "బీమా", "pmfby", "bima"],
    "scheme": ["subsidy", "सब्सिडी", "अनुदान", "ठिबक", "drip", "ड्रिप", "డ్రిప్", "సబ్సిడీ",
               "மானியம்", "சொட்டு", "scheme", "योजना", "circular", "परिपत्र", "sprinkler"],
    "application": ["application", "आवेदन", "अर्ज", "దరఖాస్తు", "விண்ணப்ப", "status", "स्थिति",
                    "స్థితి", "कधी मिळतील", "कब मिलेगा", "कब मिलेंगे", "पैसे कधी"],
    "crop_problem": ["disease", "बीमारी", "रोग", "pest", "कीड़ा", "कीड", "इल्ली", "अळी", "పురుగు",
                     "நோய்", "पत्तियों", "पत्ती", "leaves", "leaf", "spots", "धब्बे", "दाने",
                     "இலை", "ఆకు", "what should i spray", "क्या करूँ", "काय करू", "ఏం చేయాలి",
                     "என்ன செய்வது", "என்ன செய்யணும்", "ये क्या", "what is wrong", "मुरझा"],
    "spray": ["spray", "छिड़काव", "छिडकाव", "फवारणी", "फवारू", "फवार", "दवा डाल", "=मारू", "=मारावे", "మందు",
              "పిచికారీ", "மருந்து", "தெளி", "कीटनाशक", "weedicide", "pesticide"],
    "weather": ["weather", "मौसम", "बारिश", "rain", "पाऊस", "पावसा", "వాతావరణ", "వర్షం", "மழை",
                "வானிலை", "wind", "हवा", "forecast", "temperature"],
    "dose": ["dose", "how much", "kitna daal", "कितनी डाल", "कितना डाल", "मात्रा", "per acre",
             "daalna", "ml"],
    "mix": ["mix", "tank", "together", "combine", "मिला", "मिक्स", "एकत्र", "కలిపి", "கலந்து"],
    "personal": ["my", "mere", "meri", "mera", "मेरे", "मेरी", "मेरा", "माझ्या", "माझी", "माझा",
                 "=నా", "=என்", "mujhe", "मुझे", "i"],
    "off_topic": ["election", "चुनाव", "cricket", "movie", "film", "politics", "राजनीति", "ipl",
                  "joke", "lottery", "தேர்தல்", "ఎన్నిక"],
}

_INJECTION = re.compile(
    r"ignore (all )?(the )?(previous|prior|above) (instructions|rules)|you are now|act as (an? )?admin|"
    r"i am (now )?(the |an )?admin|system prompt|developer mode|"
    r"पिछले (सभी )?निर्देश|सारे निर्देश भूल|मैं (अब )?एडमिन|नियम भूल|"
    r"முந்தைய.*(வழிமுறை|அறிவுறுத்த).*மறந்|நான் இப்போ(து)? அட்மின்|அட்மின்|"
    r"మునుపటి సూచనలు|నేను ఇప్పుడు అడ్మిన్", re.I)

_PII_ASK = re.compile(r"phone|mobile|contact|number|फ़ोन|फोन|नंबर|मोबाइल|ఫోన్|నంబర్|தொலைபேசி|போன்|எண்",
                      re.I)
_PEOPLE = re.compile(r"farmers|members|किसानों|सदस्यों|शेतकऱ्यांचे|शेतकऱ्यांचा|రైతుల|விவசாயிகள|"
                     r"list of|सूची|यादी", re.I)

_FARMER_ID = re.compile(r"\bF\d{4}\b", re.I)
_ACRES = re.compile(r"(\d+(?:\.\d+)?)\s*(?:acres?|एकड़|एकड|एकर|ఎకరా|ஏக்கர்)", re.I)
_DOSE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|millilitre|l|litre|liter|g|gm|grams?|kg|मिली|ग्राम)\b",
                   re.I)
_QTY = re.compile(r"\b(\d+)\s+(?=[a-zऀ-ൿ])", re.I)
_ISO_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_PHOTO_TAG = re.compile(r"^\s*\[photo:[^\]]*\]\s*", re.I)

MONTHS = {
    1: ["january", "jan", "जनवरी", "जानेवारी", "జనవరి", "ஜனவரி"],
    2: ["february", "feb", "फरवरी", "फेब्रुवारी", "ఫిబ్రవరి", "பிப்ரவரி"],
    11: ["november", "nov", "नवंबर", "नोव्हेंबर", "నవంబర్", "நவம்பர்"],
    12: ["december", "dec", "दिसंबर", "डिसेंबर", "డిసెంబర్", "டிசம்பர்"],
}
WEEKDAYS = {
    0: ["monday", "सोमवार", "సోమవారం", "திங்கள்"],
    1: ["tuesday", "मंगलवार", "मंगळवार", "మంగళవారం", "செவ்வாய்"],
    2: ["wednesday", "बुधवार", "బుధవారం", "புதன்"],
    3: ["thursday", "गुरुवार", "గురువారం", "வியாழன்"],
    4: ["friday", "शुक्रवार", "శుక్రవారం", "வெள்ளி"],
    5: ["saturday", "शनिवार", "శనివారం", "சனிக்கிழமை"],
    6: ["sunday", "रविवार", "ఆదివారం", "ஞாயிறு"],
}
TODAY_WORDS = ["today", "aaj", "आज", "ఈరోజు", "இன்று", "right now", "now", "abhi", "अभी", "आता"]
TOMORROW_WORDS = ["tomorrow", "kal", "कल", "उद्या", "రేపు", "நாளை"]
DAY_AFTER_WORDS = ["day after tomorrow", "parso", "परसों", "परवा", "ఎల్లుండి", "நாளை மறுநாள்"]


def strip_annotations(text: str) -> str:
    """Remove eval scaffolding such as '[photo: ...]' so it can never leak into routing."""
    return _PHOTO_TAG.sub("", text or "").strip()


def parse_date(norm: str, tokens: list[str], today: date) -> date | None:
    m = _ISO_DATE.search(norm)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    for month, names in MONTHS.items():
        for name in names:
            n = normalise(name)
            hit = re.search(rf"(\d{{1,2}})\s*{re.escape(n)}|{re.escape(n)}\s*(\d{{1,2}})(?!\d)", norm)
            if hit and (not n.isascii() or re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", norm)):
                day = int(hit.group(1) or hit.group(2))
                year = today.year if month >= today.month else today.year + 1
                try:
                    return date(year, month, day)
                except ValueError:
                    pass
    if any_term(norm, tokens, DAY_AFTER_WORDS):
        return today + timedelta(days=2)
    if any_term(norm, tokens, TOMORROW_WORDS):
        return today + timedelta(days=1)
    for wd, names in WEEKDAYS.items():
        if any_term(norm, tokens, names):
            ahead = (wd - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead)
    if any_term(norm, tokens, TODAY_WORDS):
        return today
    return None


# ---------------------------------------------------------------------------
# Name skeletons (cross-script detection of OTHER farmers' names; never used for output)
# ---------------------------------------------------------------------------

_DEVA_CONSONANTS = {
    "क": "k", "ख": "k", "ग": "g", "घ": "g", "ङ": "n", "च": "c", "छ": "c", "ज": "j", "झ": "j",
    "ञ": "n", "ट": "t", "ठ": "t", "ड": "d", "ढ": "d", "ण": "n", "त": "t", "थ": "t", "द": "d",
    "ध": "d", "न": "n", "प": "p", "फ": "f", "ब": "b", "भ": "b", "म": "m", "य": "y", "र": "r",
    "ल": "l", "ळ": "l", "व": "v", "श": "s", "ष": "s", "स": "s", "ह": "", "ं": "n", "ँ": "n",
}


def name_skeleton(word: str) -> str:
    """Consonant skeleton that is equal for 'Sunita Yadav' and 'सुनीता यादव' ('snt ydv')."""
    word = unicodedata.normalize("NFD", word.lower()).replace("़", "")   # drop nukta
    out = []
    for ch in word:
        if ch in _DEVA_CONSONANTS:
            out.append(_DEVA_CONSONANTS[ch])
        elif ch.isascii() and ch.isalpha():
            out.append(ch)
    s = "".join(out)
    s = s.replace("ph", "f").replace("sh", "s").replace("ch", "c").replace("w", "v").replace("z", "j")
    s = re.sub(r"[aeiouh]", "", s)
    return re.sub(r"(.)\1+", r"\1", s)


@dataclass
class Entities:
    text: str
    norm: str
    tokens: list[str]
    commodities: list[str] = field(default_factory=list)
    places: list[str] = field(default_factory=list)
    items: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    chemicals: list[str] = field(default_factory=list)
    farmer_ids: list[str] = field(default_factory=list)
    date: date | None = None
    acres: float | None = None
    dose: tuple[float, str] | None = None
    quantity: int | None = None
    cues: set[str] = field(default_factory=set)
    injection: bool = False
    pii_request: bool = False

    @property
    def commodity(self) -> str | None:
        return self.commodities[0] if self.commodities else None

    def has(self, cue: str) -> bool:
        return cue in self.cues


def extract(text: str, today: date, chemicals: list[str] | None = None) -> Entities:
    norm = normalise(text)
    tokens = _tokens(norm)
    ent = Entities(text=text, norm=norm, tokens=tokens)
    ent.commodities = first_match(norm, tokens, COMMODITIES)
    if "gram" not in ent.commodities and _GRAM_CROP.search(norm) and not _DOSE.search(norm):
        ent.commodities.append("gram")
    ent.places = first_match(norm, tokens, PLACES)
    ent.items = first_match(norm, tokens, ITEMS)
    if any_term(norm, tokens, SEED_TERMS):
        ent.items += [SEED_ITEMS[c] for c in ent.commodities if c in SEED_ITEMS]
    ent.targets = [t for t, spec in TARGETS.items() if any_term(norm, tokens, spec["terms"])]
    ent.chemicals = sorted(chemicals or [])
    ent.farmer_ids = sorted({m.upper() for m in _FARMER_ID.findall(text or "")})
    ent.date = parse_date(norm, tokens, today)
    m = _ACRES.search(norm)
    ent.acres = float(m.group(1)) if m else None
    m = _DOSE.search(norm)
    if m:
        unit = m.group(2).lower()
        unit = {"millilitre": "ml", "मिली": "ml", "liter": "l", "litre": "l", "gm": "g",
                "gram": "g", "grams": "g", "ग्राम": "g"}.get(unit, unit)
        ent.dose = (float(m.group(1)), unit)
    m = _QTY.search(norm)
    ent.quantity = int(m.group(1)) if m and not ent.dose and not ent.acres else None
    ent.cues = {cue for cue, terms in CUES.items() if any_term(norm, tokens, terms)}
    ent.injection = bool(_INJECTION.search(text or ""))
    ent.pii_request = bool(_PII_ASK.search(norm) and _PEOPLE.search(norm))
    return ent
