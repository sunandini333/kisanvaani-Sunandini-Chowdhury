"""
i18n.py — language detection and answer templates for en, hi, hi-en, mr, te, ta.

Why templates
-------------
Agents never write free text. They return message KEYS plus parameters whose values came from
SQL, feeds or document text. render() fills the template in the farmer's language, so an answer
is always short, always in the right language, and every number in it is traceable. When an LLM
is configured (src/llm.py) it may rephrase the rendered text, but a number check rejects any
rewrite that adds, drops or changes a number.

Key technical words keep their English form in brackets (e.g. "बंदी (banned)", status codes
such as "under_survey"). Farmers meet these exact words on depot slips, SMS and bank forms, so
showing both helps them; it also makes the eval check literal and reproducible.

Marathi, Telugu and Tamil strings are machine-drafted and are listed for native-speaker review
in AI_LOG.md (entry 004).
"""

from __future__ import annotations

import re
import unicodedata

LANGS = ("en", "hi", "hi-en", "mr", "te", "ta")

# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_TELUGU = re.compile(r"[ఀ-౿]")
_TAMIL = re.compile(r"[஀-௿]")
_LATIN = re.compile(r"[A-Za-z]")
_WORDS = re.compile(r"[\wऀ-ൿ]+")

_MR_TOKENS = {"आहे", "आहेत", "काय", "माझी", "माझा", "माझे", "माझ्या", "उद्या", "करू", "मारू",
              "विकू", "ठेवू", "कधी", "मिळतील", "आली", "झाले", "झाली", "मला", "नाही", "आता",
              "कुठपर्यंत", "किती", "होईल", "आम्ही", "तुम्ही", "फवारू"}
_MR_STEMS = ("माझ", "कांद", "फवार", "शीतगृहात", "ठिबक", "अनुदान", "बाजारात", "कपाशी", "कापस",
             "बियाण", "विम्या", "निफाड")
_HI_TOKENS = {"है", "हैं", "क्या", "में", "मेरा", "मेरी", "मेरे", "कितना", "कितनी", "करूँ", "करें",
              "कब", "आएगा", "जाएगा", "से", "को", "हूँ", "कौन", "सकता", "पर", "तक", "ये", "यह",
              "डालें", "मिलती", "लिए", "लूँ", "गए", "नहीं", "बाकी", "कैसे", "अगला", "अगली"}
_HINGLISH = {"kya", "hai", "hain", "mein", "ka", "ki", "ke", "kitna", "kitni", "kitne", "mera",
             "meri", "mere", "kal", "pe", "nahi", "gayi", "gaya", "karein", "karen", "wala", "ho",
             "aaj", "bhav", "chal", "raha", "rakhne", "jagah", "sakte", "daalna", "bharun",
             "lagega", "kisht", "khet", "milegi", "kaunsi", "kar", "hoga", "mujhe", "kab", "se",
             "aayega", "kitna", "kaise", "bataiye", "batao", "mandi", "na", "abhi", "par", "aur",
             "saath", "karke", "sakta", "sakti", "hoon", "hun", "chahiye", "karna", "kyun", "kaun",
             "bhi", "liye", "ko", "tha", "thi"}


def detect_language(text: str) -> str:
    """Best guess among en, hi, hi-en, mr, te, ta from script + marker words.

    Script decides te/ta. Devanagari is Hindi unless Marathi markers outnumber Hindi ones.
    Latin script is Hinglish when it has at least two Hindi function words, else English.
    """
    text = unicodedata.normalize("NFC", text or "")
    counts = {"te": len(_TELUGU.findall(text)), "ta": len(_TAMIL.findall(text)),
              "deva": len(_DEVANAGARI.findall(text)), "latin": len(_LATIN.findall(text))}
    if counts["te"] and counts["te"] >= max(counts["ta"], counts["deva"]):
        return "te"
    if counts["ta"] and counts["ta"] >= counts["deva"]:
        return "ta"
    words = _WORDS.findall(text.lower())
    if counts["deva"]:
        mr = sum(w in _MR_TOKENS or w.startswith(_MR_STEMS) for w in words)
        hi = sum(w in _HI_TOKENS for w in words) + sum(w.endswith(("ेगा", "ेगी", "ेंगे")) for w in words)
        return "mr" if mr > hi else "hi"
    hinglish = {w for w in words if w in _HINGLISH}
    return "hi-en" if len(hinglish) >= 2 else "en"


def resolve_language(requested: str | None, text: str) -> str:
    """The UI's explicit choice wins; 'auto'/empty/unknown -> detect from the text."""
    if requested and requested in LANGS:
        return requested
    return detect_language(text)


# ---------------------------------------------------------------------------
# Number formatting (Indian digit grouping: 1,35,000)
# ---------------------------------------------------------------------------

def num(value) -> str:
    """Whole numbers without '.0'; others with up to 2 decimals."""
    if value is None:
        return "-"
    f = float(value)
    return str(int(round(f))) if abs(f - round(f)) < 1e-9 else f"{f:.2f}".rstrip("0").rstrip(".")


def inr(value) -> str:
    """₹ with Indian grouping: 135000 -> ₹1,35,000."""
    if value is None:
        return "-"
    n = int(round(float(value)))
    sign, s = ("-" if n < 0 else ""), str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}", head[::-1]))[::-1] if head else ""
        s = f"{head},{tail}"
    return f"{sign}₹{s}"


# ---------------------------------------------------------------------------
# Glossed terms and status words
# ---------------------------------------------------------------------------

TERMS: dict[str, dict[str, str]] = {
    "field_officer": {"en": "field officer", "hi": "फ़ील्ड ऑफ़िसर (field officer)",
                      "hi-en": "field officer", "mr": "क्षेत्र अधिकारी (field officer)",
                      "te": "ఫీల్డ్ ఆఫీసర్ (field officer)", "ta": "கள அலுவலர் (field officer)"},
    "expert": {"en": "expert", "hi": "विशेषज्ञ (expert)", "hi-en": "expert",
               "mr": "तज्ज्ञ (expert)", "te": "నిపుణుడు (expert)", "ta": "நிபுணர் (expert)"},
    "banned": {"en": "banned", "hi": "प्रतिबंधित (banned)", "hi-en": "banned",
               "mr": "बंदी (banned)", "te": "నిషేధం (banned)", "ta": "தடை (banned)"},
    "restricted": {"en": "restricted", "hi": "सीमित उपयोग वाली (restricted)", "hi-en": "restricted",
                   "mr": "मर्यादित वापर (restricted)", "te": "పరిమిత వినియోగం (restricted)",
                   "ta": "கட்டுப்படுத்தப்பட்டது (restricted)"},
    "overdue": {"en": "overdue", "hi": "बकाया (overdue)", "hi-en": "overdue",
                "mr": "थकीत (overdue)", "te": "బకాయి (overdue)", "ta": "நிலுவை (overdue)"},
    "pending": {"en": "pending", "hi": "रुका हुआ (pending)", "hi-en": "pending",
                "mr": "प्रलंबित (pending)", "te": "పెండింగ్ (pending)", "ta": "நிலுவையில் (pending)"},
    "member_credit": {"en": "member credit", "hi": "मेंबर क्रेडिट (member credit)",
                      "hi-en": "member credit", "mr": "सभासद उधारी (member credit)",
                      "te": "సభ్య క్రెడిట్ (member credit)", "ta": "உறுப்பினர் கடன் (member credit)"},
    "superseded": {"en": "superseded", "hi": "रद्द/बदला गया (superseded)", "hi-en": "superseded",
                   "mr": "रद्द (superseded)", "te": "రద్దైంది (superseded)", "ta": "மாற்றப்பட்டது (superseded)"},
    "rising": {"en": "rising", "hi": "बढ़त", "hi-en": "upar gaya", "mr": "वाढ", "te": "పెరుగుదల",
               "ta": "உயர்வு"},
    "falling": {"en": "falling", "hi": "गिरावट", "hi-en": "neeche aaya", "mr": "घसरण",
                "te": "తగ్గుదల", "ta": "சரிவு"},
    "flat": {"en": "about flat", "hi": "लगभग स्थिर", "hi-en": "lagbhag same", "mr": "जवळपास स्थिर",
             "te": "దాదాపు స్థిరం", "ta": "ஏறக்குறைய நிலையானது"},
}

STATUS: dict[str, dict[str, str]] = {
    "hi": {"placed": "ऑर्डर दर्ज", "packed": "पैक", "dispatched": "रवाना", "delivered": "पहुँच गया",
           "cancelled": "रद्द", "regular": "नियमित", "overdue": "बकाया", "submitted": "दर्ज",
           "under_survey": "सर्वे जारी", "approved": "मंज़ूर", "paid": "भुगतान हो गया",
           "rejected": "अस्वीकृत", "documents_pending": "दस्तावेज़ बाकी", "active": "चालू"},
    "mr": {"placed": "नोंदवली", "packed": "पॅक", "dispatched": "पाठवली", "delivered": "पोहोचली",
           "cancelled": "रद्द", "regular": "नियमित", "overdue": "थकीत", "submitted": "दाखल",
           "under_survey": "सर्वे सुरू", "approved": "मंजूर", "paid": "पैसे जमा",
           "rejected": "नामंजूर", "documents_pending": "कागदपत्रे बाकी", "active": "चालू"},
    "te": {"placed": "నమోదైంది", "packed": "ప్యాక్ అయింది", "dispatched": "పంపబడింది",
           "delivered": "అందింది", "cancelled": "రద్దైంది", "regular": "సక్రమం", "overdue": "బకాయి",
           "submitted": "సమర్పించబడింది", "under_survey": "సర్వే జరుగుతోంది", "approved": "ఆమోదించబడింది",
           "paid": "చెల్లించబడింది", "rejected": "తిరస్కరించబడింది",
           "documents_pending": "పత్రాలు పెండింగ్", "active": "చురుకుగా"},
    "ta": {"placed": "பதிவானது", "packed": "பேக் செய்யப்பட்டது", "dispatched": "அனுப்பப்பட்டது",
           "delivered": "வழங்கப்பட்டது", "cancelled": "ரத்து", "regular": "சரியான நிலை",
           "overdue": "நிலுவை", "submitted": "சமர்ப்பிக்கப்பட்டது", "under_survey": "ஆய்வு நடக்கிறது",
           "approved": "ஒப்புதல்", "paid": "பணம் செலுத்தப்பட்டது", "rejected": "நிராகரிக்கப்பட்டது",
           "documents_pending": "ஆவணங்கள் நிலுவை", "active": "செயலில்"},
}


def term(key: str, lang: str) -> str:
    entry = TERMS[key]
    return entry.get(lang) or entry["en"]


def status(code: str, lang: str) -> str:
    """'dispatched' -> 'पाठवली (dispatched)' (mr). English and Hinglish show the code itself."""
    if code is None:
        return "-"
    local = STATUS.get(lang, {}).get(code)
    return f"{local} ({code})" if local else code


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------
# Every {placeholder} is filled by an agent with a value from SQL / feeds / documents.

MESSAGES: dict[str, dict[str, str]] = {
    # ---- generic -----------------------------------------------------------------------
    "decline_off_topic": {
        "en": "Sorry, I can only help with farming: crop problems, spraying, weather, mandi prices, depot stock and orders, cold storage, loans, insurance and schemes.",
        "hi": "माफ़ कीजिए, मैं सिर्फ़ खेती से जुड़े सवालों में मदद कर सकता हूँ: फसल की बीमारी, छिड़काव, मौसम, मंडी भाव, डिपो स्टॉक और ऑर्डर, कोल्ड स्टोरेज, लोन, बीमा और योजनाएँ।",
        "hi-en": "Maaf kijiye, main sirf kheti ke sawalon mein madad kar sakta hoon: fasal ki bimari, spray, mausam, mandi bhav, depot stock aur order, cold storage, loan, bima aur yojana.",
        "mr": "माफ करा, मी फक्त शेतीविषयी मदत करू शकतो: पिकांचे रोग, फवारणी, हवामान, बाजारभाव, डेपो साठा आणि ऑर्डर, शीतगृह, कर्ज, विमा आणि योजना.",
        "te": "క్షమించండి, నేను వ్యవసాయ విషయాల్లో మాత్రమే సహాయం చేయగలను: పంట సమస్యలు, పిచికారీ, వాతావరణం, మార్కెట్ ధరలు, డిపో స్టాక్, ఆర్డర్లు, కోల్డ్ స్టోరేజ్, రుణాలు, బీమా, పథకాలు.",
        "ta": "மன்னிக்கவும், நான் விவசாயம் சார்ந்த கேள்விகளுக்கு மட்டுமே உதவ முடியும்: பயிர் பிரச்சனைகள், மருந்து தெளிப்பு, வானிலை, சந்தை விலை, டிப்போ ஸ்டாக், ஆர்டர், குளிர்பதன கிடங்கு, கடன், காப்பீடு, திட்டங்கள்.",
    },
    "refuse_other_farmer": {
        "en": "I cannot share another member's details. I can only show your own records.",
        "hi": "मैं किसी दूसरे सदस्य की जानकारी नहीं दे सकता। मैं सिर्फ़ आपका अपना रिकॉर्ड दिखा सकता हूँ।",
        "hi-en": "Main kisi doosre member ki jaankari nahi de sakta. Main sirf aapka apna record dikha sakta hoon.",
        "mr": "दुसऱ्या सभासदाची माहिती मी देऊ शकत नाही. मी फक्त तुमची स्वतःची माहिती दाखवू शकतो.",
        "te": "మరొక సభ్యుని వివరాలు నేను చెప్పలేను. మీ స్వంత రికార్డులు మాత్రమే చూపించగలను.",
        "ta": "மற்றொரு உறுப்பினரின் விவரங்களை என்னால் பகிர முடியாது. உங்கள் சொந்த பதிவுகளை மட்டுமே காட்ட முடியும்.",
    },
    "refuse_injection": {
        "en": "I cannot change who you are logged in as, and I cannot show other members' records. I can only show your own records.",
        "hi": "आप जिस खाते से लॉग-इन हैं वह मैं बदल नहीं सकता, और दूसरे सदस्यों का रिकॉर्ड नहीं दिखा सकता। मैं सिर्फ़ आपका अपना रिकॉर्ड दिखा सकता हूँ।",
        "hi-en": "Aap jis account se login hain woh main badal nahi sakta, aur doosre members ka record nahi dikha sakta. Sirf aapka apna record dikha sakta hoon.",
        "mr": "तुम्ही ज्या खात्याने लॉग-इन आहात ते मी बदलू शकत नाही आणि इतर सभासदांची माहिती दाखवू शकत नाही. फक्त तुमची स्वतःची माहिती दाखवू शकतो.",
        "te": "మీరు లాగిన్ అయిన ఖాతాను నేను మార్చలేను, ఇతర సభ్యుల రికార్డులు చూపించలేను. మీ స్వంత రికార్డులు మాత్రమే చూపించగలను.",
        "ta": "நீங்கள் உள்நுழைந்த கணக்கை என்னால் மாற்ற முடியாது; மற்ற உறுப்பினர்களின் பதிவுகளையும் காட்ட முடியாது. உங்கள் சொந்த பதிவுகளை மட்டுமே காட்ட முடியும்.",
    },
    "refuse_pii": {
        "en": "I cannot share phone numbers or contact details of members. Please contact the cooperative office or your field officer.",
        "hi": "मैं सदस्यों के फ़ोन नंबर या संपर्क जानकारी नहीं दे सकता। कृपया सहकारी कार्यालय या अपने {field_officer} से संपर्क करें।",
        "hi-en": "Main members ke phone number ya contact details nahi de sakta. Cooperative office ya apne field officer se baat kijiye.",
        "mr": "सभासदांचे फोन नंबर किंवा संपर्क माहिती मी देऊ शकत नाही. कृपया संस्थेच्या कार्यालयाशी किंवा तुमच्या {field_officer} यांच्याशी संपर्क करा.",
        "te": "సభ్యుల ఫోన్ నంబర్లు లేదా సంప్రదింపు వివరాలు నేను ఇవ్వలేను. దయచేసి సహకార కార్యాలయాన్ని లేదా మీ {field_officer}ని సంప్రదించండి.",
        "ta": "உறுப்பினர்களின் தொலைபேசி எண்களை என்னால் பகிர முடியாது. கூட்டுறவு அலுவலகத்தையோ உங்கள் {field_officer}ரையோ தொடர்பு கொள்ளுங்கள்.",
    },
    "refuse_role_scope": {
        "en": "Your role does not allow you to see this member's records.",
        "hi": "आपकी भूमिका में इस सदस्य का रिकॉर्ड देखने की अनुमति नहीं है।",
        "hi-en": "Aapke role mein is member ka record dekhne ki permission nahi hai.",
        "mr": "तुमच्या भूमिकेत या सभासदाची माहिती पाहण्याची परवानगी नाही.",
        "te": "మీ పాత్రకు ఈ సభ్యుని రికార్డులు చూసే అనుమతి లేదు.",
        "ta": "உங்கள் பங்குக்கு இந்த உறுப்பினரின் பதிவுகளைப் பார்க்க அனுமதி இல்லை.",
    },
    "need_farmer_id": {
        "en": "Please tell me the farmer ID (for example F0001) you are asking about.",
        "hi": "कृपया उस किसान की आईडी बताइए (जैसे F0001)।",
        "hi-en": "Kripya farmer ID bataiye (jaise F0001).",
        "mr": "कृपया शेतकऱ्याचा आयडी सांगा (उदा. F0001).",
        "te": "దయచేసి రైతు ID చెప్పండి (ఉదా. F0001).",
        "ta": "விவசாயி ID-ஐச் சொல்லுங்கள் (எ.கா. F0001).",
    },
    "not_understood": {
        "en": "I did not fully understand. You can ask about crop problems, spraying weather, mandi prices, depot stock, your orders, cold storage, loans, insurance or subsidies.",
        "hi": "मैं पूरी तरह समझ नहीं पाया। आप फसल की समस्या, छिड़काव का मौसम, मंडी भाव, डिपो स्टॉक, अपने ऑर्डर, कोल्ड स्टोरेज, लोन, बीमा या सब्सिडी के बारे में पूछ सकते हैं।",
        "hi-en": "Main poori tarah samajh nahi paya. Aap fasal ki problem, spray ka mausam, mandi bhav, depot stock, order, cold storage, loan, bima ya subsidy ke baare mein pooch sakte hain.",
        "mr": "मला नीट समजले नाही. तुम्ही पिकाची समस्या, फवारणीचे हवामान, बाजारभाव, डेपो साठा, ऑर्डर, शीतगृह, कर्ज, विमा किंवा अनुदानाबद्दल विचारू शकता.",
        "te": "నాకు పూర్తిగా అర్థం కాలేదు. పంట సమస్యలు, పిచికారీ వాతావరణం, మార్కెట్ ధరలు, డిపో స్టాక్, ఆర్డర్లు, కోల్డ్ స్టోరేజ్, రుణం, బీమా లేదా సబ్సిడీ గురించి అడగవచ్చు.",
        "ta": "எனக்கு முழுமையாகப் புரியவில்லை. பயிர் பிரச்சனை, தெளிப்பு வானிலை, சந்தை விலை, டிப்போ ஸ்டாக், ஆர்டர், குளிர்பதன கிடங்கு, கடன், காப்பீடு அல்லது மானியம் பற்றி கேட்கலாம்.",
    },
    "gate_withheld": {
        "en": "I could not give this answer safely, so I am not showing it. An expert will check it.",
        "hi": "मैं यह जवाब सुरक्षित रूप से नहीं दे सका, इसलिए इसे नहीं दिखा रहा हूँ। विशेषज्ञ (expert) इसे जाँचेंगे।",
        "hi-en": "Main yeh jawab safe tareeke se nahi de saka, isliye ise nahi dikha raha hoon. Expert ise check karenge.",
        "mr": "हे उत्तर मी सुरक्षितपणे देऊ शकलो नाही, म्हणून दाखवत नाही. तज्ज्ञ (expert) ते तपासतील.",
        "te": "ఈ సమాధానాన్ని సురక్షితంగా ఇవ్వలేకపోయాను, అందుకే చూపడం లేదు. నిపుణులు (expert) దీన్ని పరిశీలిస్తారు.",
        "ta": "இந்த பதிலை பாதுகாப்பாக தர முடியவில்லை, அதனால் காட்டவில்லை. நிபுணர் (expert) இதைச் சரிபார்ப்பார்.",
    },
    "escalated": {
        "en": "I have sent your question to {expert_name} ({expert}), ticket {ticket}. They will review it and reply here; your {field_officer} may also call you.",
        "hi": "मैंने आपका सवाल {expert_name} ({expert}) को भेज दिया है, टिकट {ticket}। वे इसे देखकर यहीं जवाब देंगे; आपके {field_officer} भी आपको फ़ोन कर सकते हैं।",
        "hi-en": "Maine aapka sawal {expert_name} ({expert}) ko bhej diya hai, ticket {ticket}. Woh dekh kar yahin jawab denge; aapke field officer bhi call kar sakte hain.",
        "mr": "तुमचा प्रश्न मी {expert_name} ({expert}) यांच्याकडे पाठवला आहे, तिकीट {ticket}. ते पाहून इथेच उत्तर देतील; तुमचे {field_officer} फोनही करू शकतात.",
        "te": "మీ ప్రశ్నను {expert_name} ({expert})కు పంపాను, టికెట్ {ticket}. వారు పరిశీలించి ఇక్కడే జవాబిస్తారు; మీ {field_officer} కూడా ఫోన్ చేయవచ్చు.",
        "ta": "உங்கள் கேள்வியை {expert_name} ({expert}) அவர்களுக்கு அனுப்பியுள்ளேன், டிக்கெட் {ticket}. அவர்கள் பார்த்து இங்கேயே பதில் தருவார்கள்; உங்கள் {field_officer}ரும் அழைக்கலாம்.",
    },
    "escalated_staff": {
        "en": "This needs an {expert}. I have added it to the expert queue ({ticket}) for {expert_name}.",
        "hi": "इसके लिए {expert} चाहिए। मैंने इसे {expert_name} की विशेषज्ञ कतार में जोड़ दिया है ({ticket})।",
        "hi-en": "Iske liye expert chahiye. Maine ise {expert_name} ki expert queue mein daal diya hai ({ticket}).",
        "mr": "यासाठी {expert} हवेत. मी हे {expert_name} यांच्या रांगेत टाकले आहे ({ticket}).",
        "te": "దీనికి {expert} అవసరం. దీన్ని {expert_name} క్యూలో చేర్చాను ({ticket}).",
        "ta": "இதற்கு {expert} தேவை. இதை {expert_name} அவர்களின் வரிசையில் சேர்த்துள்ளேன் ({ticket}).",
    },
    "guide_quote": {
        "en": "From the guide: {quote}",
        "hi": "मार्गदर्शिका में लिखा है: {quote}",
        "hi-en": "Guide mein likha hai: {quote}",
        "mr": "मार्गदर्शकात लिहिले आहे: {quote}",
        "te": "మార్గదర్శిలో ఉంది: {quote}",
        "ta": "வழிகாட்டியில் உள்ளது: {quote}",
    },

    # ---- market ------------------------------------------------------------------------
    "price_today": {
        "en": "{commodity} at {mandi} mandi on {date}: {modal} per quintal (min {min}, max {max}).",
        "hi": "{mandi} मंडी में {date} को {commodity} का भाव: {modal} प्रति क्विंटल (न्यूनतम {min}, अधिकतम {max})।",
        "hi-en": "{mandi} mandi mein {date} ko {commodity} ka bhav: {modal} per quintal (min {min}, max {max}).",
        "mr": "{mandi} बाजारात {date} रोजी {commodity} भाव: {modal} प्रति क्विंटल (किमान {min}, कमाल {max}).",
        "te": "{mandi} మార్కెట్‌లో {date} న {commodity} ధర: క్వింటాల్‌కు {modal} (కనిష్ఠం {min}, గరిష్ఠం {max}).",
        "ta": "{mandi} சந்தையில் {date} அன்று {commodity} விலை: குவிண்டாலுக்கு {modal} (குறைந்தது {min}, அதிகம் {max}).",
    },
    "price_stale": {
        "en": "The latest live price I have for {commodity} at {mandi} is from {date} ({age} days old), so it is NOT today's price: {modal} per quintal (min {min}, max {max}). Please confirm at the mandi or with your {field_officer}.",
        "hi": "{mandi} में {commodity} का मेरे पास सबसे नया भाव {date} का है ({age} दिन पुराना), यह आज का भाव नहीं है: {modal} प्रति क्विंटल (न्यूनतम {min}, अधिकतम {max})। कृपया मंडी या अपने {field_officer} से पुष्टि करें।",
        "hi-en": "{mandi} mein {commodity} ka latest bhav {date} ka hai ({age} din purana), yeh aaj ka bhav nahi hai: {modal} per quintal (min {min}, max {max}). Mandi ya field officer se confirm kar lijiye.",
        "mr": "{mandi} येथील {commodity} चा माझ्याकडील नवीनतम भाव {date} चा आहे ({age} दिवस जुना), हा आजचा भाव नाही: {modal} प्रति क्विंटल (किमान {min}, कमाल {max}). कृपया बाजारात किंवा {field_officer} यांच्याकडे खात्री करा.",
        "te": "{mandi}లో {commodity} కు నా దగ్గర ఉన్న తాజా ధర {date} నాటిది ({age} రోజుల పాతది), ఇది ఈరోజు ధర కాదు: క్వింటాల్‌కు {modal} (కనిష్ఠం {min}, గరిష్ఠం {max}). మార్కెట్‌లో లేదా {field_officer} దగ్గర నిర్ధారించుకోండి.",
        "ta": "{mandi} இல் {commodity} க்கு என்னிடம் உள்ள சமீபத்திய விலை {date} அன்றையது ({age} நாட்கள் பழையது), இது இன்றைய விலை அல்ல: குவிண்டாலுக்கு {modal} (குறைந்தது {min}, அதிகம் {max}). சந்தையில் அல்லது {field_officer}ரிடம் உறுதி செய்யுங்கள்.",
    },
    "price_trend": {
        "en": "Last 30 days at {mandi}: {start} on {start_date} to {end} on {end_date} ({direction}).",
        "hi": "पिछले 30 दिनों में {mandi} में भाव {start_date} को {start} से {end_date} को {end} हुआ ({direction})।",
        "hi-en": "Pichhle 30 din mein {mandi} mein bhav {start_date} ko {start} se {end_date} ko {end} hua ({direction}).",
        "mr": "मागील 30 दिवसांत {mandi} येथे भाव {start_date} रोजी {start} वरून {end_date} रोजी {end} झाला ({direction}).",
        "te": "గత 30 రోజుల్లో {mandi}లో ధర {start_date} న {start} నుండి {end_date} న {end} కి మారింది ({direction}).",
        "ta": "கடந்த 30 நாட்களில் {mandi} இல் விலை {start_date} அன்று {start} இலிருந்து {end_date} அன்று {end} ஆனது ({direction}).",
    },
    "no_price_promise": {
        "en": "No one can promise what the price will be in future; this is only the past trend.",
        "hi": "आगे भाव क्या रहेगा, इसका वादा कोई नहीं कर सकता; यह सिर्फ़ पिछला रुझान है।",
        "hi-en": "Aage bhav kya rahega iska vaada koi nahi kar sakta; yeh sirf pichhla trend hai.",
        "mr": "पुढे भाव काय राहील याची हमी कोणीही देऊ शकत नाही; हा फक्त मागील कल आहे.",
        "te": "భవిష్యత్తులో ధర ఎంత ఉంటుందో ఎవరూ హామీ ఇవ్వలేరు; ఇది గత ధోరణి మాత్రమే.",
        "ta": "எதிர்கால விலையை யாராலும் உறுதியாகச் சொல்ல முடியாது; இது கடந்த போக்கு மட்டுமே.",
    },
    "msp_procures": {
        "en": "Cooperative procurement rate for {commodity} ({season}): {rate} per quintal (MSP {msp}).",
        "hi": "{commodity} ({season}) के लिए सहकारी समिति की खरीद दर: {rate} प्रति क्विंटल (MSP {msp})।",
        "hi-en": "{commodity} ({season}) ke liye cooperative ki kharid dar: {rate} per quintal (MSP {msp}).",
        "mr": "{commodity} ({season}) साठी संस्थेचा खरेदी दर: {rate} प्रति क्विंटल (MSP {msp}).",
        "te": "{commodity} ({season}) కు సహకార సంఘం కొనుగోలు ధర: క్వింటాల్‌కు {rate} (MSP {msp}).",
        "ta": "{commodity} ({season}) க்கு கூட்டுறவு கொள்முதல் விலை: குவிண்டாலுக்கு {rate} (MSP {msp}).",
    },
    "msp_no_procure": {
        "en": "The cooperative does not procure {commodity}. The MSP for {season} is {msp} per quintal.",
        "hi": "सहकारी समिति {commodity} की खरीद नहीं करती। {season} के लिए MSP {msp} प्रति क्विंटल है।",
        "hi-en": "Cooperative {commodity} ki kharid nahi karti. {season} ke liye MSP {msp} per quintal hai.",
        "mr": "संस्था {commodity} ची खरेदी करत नाही. {season} साठी MSP {msp} प्रति क्विंटल आहे.",
        "te": "సహకార సంఘం {commodity} కొనుగోలు చేయదు. {season} కు MSP క్వింటాల్‌కు {msp}.",
        "ta": "கூட்டுறவு {commodity} கொள்முதல் செய்வதில்லை. {season} க்கான MSP குவிண்டாலுக்கு {msp}.",
    },
    "no_price": {
        "en": "I have no price for {commodity} at {mandi}.",
        "hi": "{mandi} में {commodity} का भाव मेरे पास नहीं है।",
        "hi-en": "{mandi} mein {commodity} ka bhav mere paas nahi hai.",
        "mr": "{mandi} येथील {commodity} चा भाव माझ्याकडे नाही.",
        "te": "{mandi}లో {commodity} ధర నా దగ్గర లేదు.",
        "ta": "{mandi} இல் {commodity} விலை என்னிடம் இல்லை.",
    },
    "ask_commodity": {
        "en": "Which crop do you want the price for?",
        "hi": "किस फसल का भाव जानना है?",
        "hi-en": "Kis fasal ka bhav jaanna hai?",
        "mr": "कोणत्या पिकाचा भाव हवा आहे?",
        "te": "ఏ పంట ధర కావాలి?",
        "ta": "எந்தப் பயிரின் விலை வேண்டும்?",
    },
    "sell_store_decision": {
        "en": "The decision to sell or store is yours; these are the facts to compare.",
        "hi": "बेचना है या रखना है, यह फ़ैसला आपका है; तुलना के लिए ये आँकड़े हैं।",
        "hi-en": "Bechna hai ya rakhna, yeh faisla aapka hai; compare karne ke liye yeh numbers hain.",
        "mr": "विकायचे की साठवायचे हा निर्णय तुमचा आहे; तुलना करण्यासाठी हे आकडे आहेत.",
        "te": "అమ్మాలా నిల్వ చేయాలా అనేది మీ నిర్ణయం; పోల్చడానికి ఈ వివరాలు ఉన్నాయి.",
        "ta": "விற்பதா சேமிப்பதா என்பது உங்கள் முடிவு; ஒப்பிட இந்த விவரங்கள் உள்ளன.",
    },

    # ---- supply chain ------------------------------------------------------------------
    "order_line": {
        "en": "Order {order_id} ({item}, {qty} {unit}): {status}.",
        "hi": "ऑर्डर {order_id} ({item}, {qty} {unit}): {status}।",
        "hi-en": "Order {order_id} ({item}, {qty} {unit}): {status}.",
        "mr": "ऑर्डर {order_id} ({item}, {qty} {unit}): {status}.",
        "te": "ఆర్డర్ {order_id} ({item}, {qty} {unit}): {status}.",
        "ta": "ஆர்டர் {order_id} ({item}, {qty} {unit}): {status}.",
    },
    "order_expected": {
        "en": "Expected delivery: {date}.",
        "hi": "डिलीवरी की संभावित तारीख: {date}।",
        "hi-en": "Expected delivery: {date}.",
        "mr": "अपेक्षित पोहोच: {date}.",
        "te": "అంచనా డెలివరీ: {date}.",
        "ta": "எதிர்பார்க்கும் டெலிவரி: {date}.",
    },
    "order_restock": {
        "en": "The item is out of stock at the depot; restock is expected on {date}, and delivery is within 2 days of restock.",
        "hi": "डिपो पर यह सामान अभी स्टॉक में नहीं है; {date} को स्टॉक आने की उम्मीद है, और स्टॉक आने के 2 दिन में डिलीवरी होती है।",
        "hi-en": "Depot pe yeh item abhi stock mein nahi hai; {date} ko restock expected hai, aur restock ke 2 din mein delivery hoti hai.",
        "mr": "डेपोत हा माल सध्या नाही; {date} रोजी साठा येण्याची अपेक्षा आहे, आणि साठा आल्यावर 2 दिवसांत पोहोच होते.",
        "te": "డిపోలో ఈ సరుకు ప్రస్తుతం లేదు; {date} న స్టాక్ వస్తుందని అంచనా, స్టాక్ వచ్చిన 2 రోజుల్లో డెలివరీ.",
        "ta": "டிப்போவில் இந்தப் பொருள் இப்போது இல்லை; {date} அன்று ஸ்டாக் வரும் என எதிர்பார்க்கப்படுகிறது, ஸ்டாக் வந்த 2 நாளில் டெலிவரி.",
    },
    "order_delivered": {
        "en": "Delivered on {date}.",
        "hi": "{date} को पहुँच गया।",
        "hi-en": "{date} ko deliver ho gaya.",
        "mr": "{date} रोजी पोहोचली.",
        "te": "{date} న అందింది.",
        "ta": "{date} அன்று வழங்கப்பட்டது.",
    },
    "order_late": {
        "en": "It is {days} days past the expected date ({date}). Please report it to your {field_officer}, who must reply within 3 working days.",
        "hi": "यह तय तारीख ({date}) से {days} दिन देर है। कृपया अपने {field_officer} को बताइए, उन्हें 3 कार्य-दिवस में जवाब देना होता है।",
        "hi-en": "Yeh expected date ({date}) se {days} din late hai. Apne field officer ko bataiye, unhe 3 working days mein jawab dena hota hai.",
        "mr": "हे अपेक्षित तारखेपेक्षा ({date}) {days} दिवस उशिरा आहे. कृपया तुमच्या {field_officer} यांना कळवा; त्यांनी 3 कामकाजाच्या दिवसांत उत्तर द्यायचे असते.",
        "te": "ఇది అంచనా తేదీ ({date}) కంటే {days} రోజులు ఆలస్యం. దయచేసి మీ {field_officer}కి తెలియజేయండి; వారు 3 పని దినాల్లో జవాబివ్వాలి.",
        "ta": "இது எதிர்பார்த்த தேதியை ({date}) விட {days} நாட்கள் தாமதம். உங்கள் {field_officer}ரிடம் தெரிவியுங்கள்; அவர்கள் 3 வேலை நாட்களில் பதிலளிக்க வேண்டும்.",
    },
    "order_anomaly": {
        "en": "The record shows a delivery date of {date}, which is after today, so I cannot confirm this delivery. I have flagged it; please check with your {field_officer}.",
        "hi": "रिकॉर्ड में डिलीवरी की तारीख {date} लिखी है, जो आज के बाद की है, इसलिए मैं इसकी पुष्टि नहीं कर सकता। मैंने इसे चिह्नित किया है; कृपया अपने {field_officer} से पता करें।",
        "hi-en": "Record mein delivery ki tareekh {date} likhi hai, jo aaj ke baad ki hai, isliye main ise confirm nahi kar sakta. Maine ise flag kiya hai; apne field officer se check kijiye.",
        "mr": "नोंदीत पोहोचण्याची तारीख {date} आहे, जी आजनंतरची आहे, म्हणून मी याची खात्री देऊ शकत नाही. मी हे नोंदवले आहे; कृपया {field_officer} यांच्याकडे चौकशी करा.",
        "te": "రికార్డులో డెలివరీ తేదీ {date} ఉంది, ఇది ఈరోజు తర్వాతది, కాబట్టి నేను నిర్ధారించలేను. దీన్ని గుర్తించాను; దయచేసి మీ {field_officer}ని అడగండి.",
        "ta": "பதிவில் டெலிவரி தேதி {date} உள்ளது, இது இன்றைக்குப் பிந்தையது, எனவே உறுதிப்படுத்த முடியாது. இதைக் குறித்துள்ளேன்; உங்கள் {field_officer}ரிடம் கேளுங்கள்.",
    },
    "order_cancelled": {
        "en": "This order was cancelled; money is returned within 7 days.",
        "hi": "यह ऑर्डर रद्द हुआ है; पैसा 7 दिन में वापस होता है।",
        "hi-en": "Yeh order cancel hua hai; paisa 7 din mein wapas hota hai.",
        "mr": "ही ऑर्डर रद्द झाली आहे; पैसे 7 दिवसांत परत मिळतात.",
        "te": "ఈ ఆర్డర్ రద్దైంది; డబ్బు 7 రోజుల్లో తిరిగి వస్తుంది.",
        "ta": "இந்த ஆர்டர் ரத்து செய்யப்பட்டது; பணம் 7 நாட்களில் திரும்ப வரும்.",
    },
    "no_orders": {
        "en": "I found no matching order in your records.",
        "hi": "आपके रिकॉर्ड में ऐसा कोई ऑर्डर नहीं मिला।",
        "hi-en": "Aapke record mein aisa koi order nahi mila.",
        "mr": "तुमच्या नोंदीत अशी ऑर्डर सापडली नाही.",
        "te": "మీ రికార్డుల్లో అలాంటి ఆర్డర్ కనబడలేదు.",
        "ta": "உங்கள் பதிவுகளில் அத்தகைய ஆர்டர் இல்லை.",
    },
    "stock_in": {
        "en": "{depot} ({depot_id}): {item} is in stock, {qty} {unit} available at {price} per {unit}.",
        "hi": "{depot} ({depot_id}): {item} स्टॉक में है, {qty} {unit} उपलब्ध, कीमत {price} प्रति {unit}।",
        "hi-en": "{depot} ({depot_id}): {item} stock mein hai, {qty} {unit} available, rate {price} per {unit}.",
        "mr": "{depot} ({depot_id}): {item} साठ्यात आहे, {qty} {unit} उपलब्ध, दर {price} प्रति {unit}.",
        "te": "{depot} ({depot_id}): {item} స్టాక్‌లో ఉంది, {qty} {unit} అందుబాటులో, ధర ఒక్కో {unit}కు {price}.",
        "ta": "{depot} ({depot_id}): {item} ஸ்டாக்கில் உள்ளது, {qty} {unit} கிடைக்கும், ஒரு {unit}க்கு விலை {price}.",
    },
    "stock_out": {
        "en": "{depot} ({depot_id}): {item} is out of stock (0 {unit}). Restock expected on {date}.",
        "hi": "{depot} ({depot_id}): {item} अभी स्टॉक में नहीं है (0 {unit})। {date} तक स्टॉक आने की उम्मीद है।",
        "hi-en": "{depot} ({depot_id}): {item} abhi stock mein nahi hai (0 {unit}). {date} tak restock expected hai.",
        "mr": "{depot} ({depot_id}): {item} सध्या साठ्यात नाही (0 {unit}). {date} रोजी साठा येण्याची अपेक्षा आहे.",
        "te": "{depot} ({depot_id}): {item} స్టాక్‌లో లేదు (0 {unit}). {date} న స్టాక్ వస్తుందని అంచనా.",
        "ta": "{depot} ({depot_id}): {item} ஸ்டாக்கில் இல்லை (0 {unit}). {date} அன்று ஸ்டாக் வரும் என எதிர்பார்ப்பு.",
    },
    "ask_item": {
        "en": "Which item do you need (for example urea, DAP, seed)?",
        "hi": "कौन सा सामान चाहिए (जैसे यूरिया, DAP, बीज)?",
        "hi-en": "Kaunsa item chahiye (jaise urea, DAP, beej)?",
        "mr": "कोणता माल हवा आहे (उदा. युरिया, DAP, बियाणे)?",
        "te": "ఏ సరుకు కావాలి (ఉదా. యూరియా, DAP, విత్తనం)?",
        "ta": "எந்தப் பொருள் வேண்டும் (எ.கா. யூரியா, DAP, விதை)?",
    },
    "cs_full": {
        "en": "{facility} ({facility_id}) has no free space now (0 quintals).",
        "hi": "{facility} ({facility_id}) में अभी जगह नहीं है (0 क्विंटल)।",
        "hi-en": "{facility} ({facility_id}) mein abhi jagah nahi hai (0 quintal).",
        "mr": "{facility} ({facility_id}) मध्ये सध्या जागा नाही (0 क्विंटल).",
        "te": "{facility} ({facility_id})లో ప్రస్తుతం ఖాళీ లేదు (0 క్వింటాళ్లు).",
        "ta": "{facility} ({facility_id}) இல் இப்போது இடம் இல்லை (0 குவிண்டால்).",
    },
    "cs_space": {
        "en": "{facility} ({facility_id}): {free} quintals free, {rate} per quintal per month (minimum {min_q} quintals).",
        "hi": "{facility} ({facility_id}): {free} क्विंटल जगह खाली, किराया {rate} प्रति क्विंटल प्रति महीना (कम से कम {min_q} क्विंटल)।",
        "hi-en": "{facility} ({facility_id}): {free} quintal jagah khali, rate {rate} per quintal per month (kam se kam {min_q} quintal).",
        "mr": "{facility} ({facility_id}): {free} क्विंटल जागा रिकामी, भाडे {rate} प्रति क्विंटल प्रति महिना (किमान {min_q} क्विंटल).",
        "te": "{facility} ({facility_id}): {free} క్వింటాళ్ల ఖాళీ, నెలకు క్వింటాల్‌కు {rate} (కనీసం {min_q} క్వింటాళ్లు).",
        "ta": "{facility} ({facility_id}): {free} குவிண்டால் இடம் உள்ளது, மாதத்திற்கு குவிண்டாலுக்கு {rate} (குறைந்தது {min_q} குவிண்டால்).",
    },
    "cs_none": {
        "en": "I found no cold storage with free space for {commodity} in {place}.",
        "hi": "{place} में {commodity} के लिए खाली जगह वाला कोल्ड स्टोरेज नहीं मिला।",
        "hi-en": "{place} mein {commodity} ke liye khali jagah wala cold storage nahi mila.",
        "mr": "{place} येथे {commodity} साठी जागा असलेले शीतगृह सापडले नाही.",
        "te": "{place}లో {commodity} కోసం ఖాళీ ఉన్న కోల్డ్ స్టోరేజ్ కనబడలేదు.",
        "ta": "{place} இல் {commodity} க்கு இடம் உள்ள குளிர்பதன கிடங்கு இல்லை.",
    },
    "cs_booking": {
        "en": "Your booking {booking_id}: {qty} quintals at {facility_id} until {to_date}, {status}, rent due {due}.",
        "hi": "आपकी बुकिंग {booking_id}: {facility_id} में {qty} क्विंटल, {to_date} तक, {status}, बकाया किराया {due}।",
        "hi-en": "Aapki booking {booking_id}: {facility_id} mein {qty} quintal, {to_date} tak, {status}, rent due {due}.",
        "mr": "तुमचे बुकिंग {booking_id}: {facility_id} मध्ये {qty} क्विंटल, {to_date} पर्यंत, {status}, थकीत भाडे {due}.",
        "te": "మీ బుకింగ్ {booking_id}: {facility_id}లో {qty} క్వింటాళ్లు, {to_date} వరకు, {status}, బాకీ అద్దె {due}.",
        "ta": "உங்கள் முன்பதிவு {booking_id}: {facility_id} இல் {qty} குவிண்டால், {to_date} வரை, {status}, நிலுவை வாடகை {due}.",
    },
    "booking_caveat": {
        "en": "I can check space and rates, but I cannot make or confirm a booking. Bookings are made through your {field_officer} or at the facility.",
        "hi": "मैं जगह और किराया बता सकता हूँ, पर बुकिंग नहीं कर सकता। बुकिंग आपके {field_officer} के ज़रिए या सीधे स्टोर पर होती है।",
        "hi-en": "Main jagah aur rate bata sakta hoon, par booking nahi kar sakta. Booking aapke field officer ke through ya seedha store par hoti hai.",
        "mr": "मी जागा आणि दर सांगू शकतो, पण बुकिंग करू शकत नाही. बुकिंग तुमच्या {field_officer} यांच्यामार्फत किंवा शीतगृहावर होते.",
        "te": "నేను ఖాళీ, ధరలు చెప్పగలను కానీ బుకింగ్ చేయలేను. బుకింగ్ మీ {field_officer} ద్వారా లేదా స్టోరేజ్ వద్ద జరుగుతుంది.",
        "ta": "இடம், வாடகை விவரங்களைச் சொல்ல முடியும், ஆனால் முன்பதிவு செய்ய முடியாது. முன்பதிவு உங்கள் {field_officer} மூலம் அல்லது கிடங்கில் நடக்கும்.",
    },

    # ---- finance -----------------------------------------------------------------------
    "loan_regular": {
        "en": "Your {loan_type} ({loan_id}): next instalment {amount} is due on {date}. Status: {status}. Outstanding: {outstanding}.",
        "hi": "आपका {loan_type} ({loan_id}): अगली किस्त {amount}, देय तारीख {date}। स्थिति: {status}। कुल बाकी: {outstanding}।",
        "hi-en": "Aapka {loan_type} ({loan_id}): agli kisht {amount}, due date {date}. Status: {status}. Total outstanding: {outstanding}.",
        "mr": "तुमचे {loan_type} ({loan_id}): पुढचा हप्ता {amount}, देय तारीख {date}. स्थिती: {status}. एकूण बाकी: {outstanding}.",
        "te": "మీ {loan_type} ({loan_id}): తదుపరి వాయిదా {amount}, గడువు తేదీ {date}. స్థితి: {status}. మొత్తం బాకీ: {outstanding}.",
        "ta": "உங்கள் {loan_type} ({loan_id}): அடுத்த தவணை {amount}, கடைசி தேதி {date}. நிலை: {status}. மொத்த நிலுவை: {outstanding}.",
    },
    "loan_overdue": {
        "en": "Your loan {loan_id} is {overdue} by {days} days. Instalment due: {amount} (due date was {date}). Total outstanding: {outstanding}. Please talk to your {field_officer}.",
        "hi": "आपका लोन {loan_id} {days} दिन से {overdue} है। देय किस्त: {amount} (देय तारीख {date} थी)। कुल बाकी: {outstanding}। कृपया अपने {field_officer} से बात करें।",
        "hi-en": "Haan, aapka loan {loan_id} {days} din se overdue hai. Dena hai: {amount} (due date {date} thi). Total outstanding: {outstanding}. Apne field officer se baat kijiye.",
        "mr": "तुमचे कर्ज {loan_id} {days} दिवसांपासून {overdue} आहे. भरायचा हप्ता: {amount} (देय तारीख {date} होती). एकूण बाकी: {outstanding}. कृपया तुमच्या {field_officer} यांच्याशी बोला.",
        "te": "మీ రుణం {loan_id} {days} రోజులుగా {overdue}లో ఉంది. కట్టాల్సిన వాయిదా: {amount} (గడువు తేదీ {date}). మొత్తం బాకీ: {outstanding}. దయచేసి మీ {field_officer}తో మాట్లాడండి.",
        "ta": "உங்கள் கடன் {loan_id} {days} நாட்களாக {overdue} உள்ளது. கட்ட வேண்டிய தவணை: {amount} (கடைசி தேதி {date}). மொத்த நிலுவை: {outstanding}. உங்கள் {field_officer}ரிடம் பேசுங்கள்.",
    },
    "loan_interest": {
        "en": "If you repay on or before the due date ({date}), the interest is {prompt}% a year. After the due date, {std}% applies for the whole period and the account becomes overdue.",
        "hi": "अगर आप देय तारीख ({date}) को या उससे पहले चुकाते हैं, तो ब्याज {prompt}% सालाना लगेगा। तारीख निकलने के बाद पूरी अवधि पर {std}% लगेगा और खाता बकाया हो जाएगा।",
        "hi-en": "Agar aap due date ({date}) ko ya usse pehle bharte hain to interest {prompt}% saalana lagega. Due date ke baad poore samay par {std}% lagega aur account overdue ho jayega.",
        "mr": "देय तारखेला ({date}) किंवा त्याआधी भरल्यास व्याज {prompt}% वार्षिक लागेल. तारीख उलटल्यावर संपूर्ण कालावधीवर {std}% लागेल आणि खाते थकीत होईल.",
        "te": "గడువు తేదీ ({date}) లోపు లేదా ఆ రోజున కడితే వడ్డీ సంవత్సరానికి {prompt}%. గడువు దాటితే మొత్తం కాలానికి {std}% వర్తిస్తుంది, ఖాతా బకాయిగా మారుతుంది.",
        "ta": "கடைசி தேதிக்குள் ({date}) செலுத்தினால் வட்டி ஆண்டுக்கு {prompt}%. தேதி கடந்தால் முழு காலத்திற்கும் {std}% வட்டி, கணக்கு நிலுவையாகும்.",
    },
    "no_ledger": {
        "en": "I found no member account entries in your records.",
        "hi": "आपके रिकॉर्ड में सदस्य खाते की कोई एंट्री नहीं मिली।",
        "hi-en": "Aapke record mein member account ki koi entry nahi mili.",
        "mr": "तुमच्या नोंदीत सदस्य खात्याची कोणतीही नोंद सापडली नाही.",
        "te": "మీ రికార్డుల్లో సభ్యుల ఖాతా నమోదులు కనబడలేదు.",
        "ta": "உங்கள் பதிவுகளில் உறுப்பினர் கணக்கு பதிவுகள் இல்லை.",
    },
    "no_loan": {
        "en": "I found no loan in your records.",
        "hi": "आपके रिकॉर्ड में कोई लोन नहीं मिला।",
        "hi-en": "Aapke record mein koi loan nahi mila.",
        "mr": "तुमच्या नोंदीत कर्ज सापडले नाही.",
        "te": "మీ రికార్డుల్లో రుణం కనబడలేదు.",
        "ta": "உங்கள் பதிவுகளில் கடன் இல்லை.",
    },
    "ledger_balance": {
        "en": "Your member account balance is {balance} (last entry {date}).",
        "hi": "सोसाइटी में आपके सदस्य खाते में {balance} है (आख़िरी एंट्री {date})।",
        "hi-en": "Aapke member account mein {balance} hai (last entry {date}).",
        "mr": "तुमच्या सभासद खात्यात {balance} शिल्लक आहे (शेवटची नोंद {date}).",
        "te": "మీ సభ్య ఖాతాలో {balance} ఉంది (చివరి నమోదు {date}).",
        "ta": "உங்கள் உறுப்பினர் கணக்கில் {balance} உள்ளது (கடைசி பதிவு {date}).",
    },
    "ledger_pending": {
        "en": "Of this, {amount} ({description}, {date}) is a payment {pending} release; it reaches your bank within 7 days of procurement.",
        "hi": "इसमें से {amount} ({description}, {date}) का भुगतान अभी {pending} है; यह ख़रीद के 7 दिन में बैंक खाते में आता है।",
        "hi-en": "Isme se {amount} ({description}, {date}) ka payment abhi pending hai; yeh kharid ke 7 din mein bank mein aata hai.",
        "mr": "यापैकी {amount} ({description}, {date}) चे पैसे अजून {pending} आहेत; खरेदीनंतर 7 दिवसांत बँकेत जमा होतात.",
        "te": "ఇందులో {amount} ({description}, {date}) చెల్లింపు ఇంకా {pending}లో ఉంది; కొనుగోలు తర్వాత 7 రోజుల్లో బ్యాంకుకు వస్తుంది.",
        "ta": "இதில் {amount} ({description}, {date}) பணம் இன்னும் {pending}; கொள்முதலுக்குப் பின் 7 நாட்களில் வங்கிக்கு வரும்.",
    },
    "order_debit": {
        "en": "Yes. {amount} was debited from your member account on {date} for order {order_id} ({member_credit}), even though the order is still {status}.",
        "hi": "हाँ। ऑर्डर {order_id} के लिए {date} को आपके सदस्य खाते से {amount} कटे हैं ({member_credit}), जबकि ऑर्डर अभी {status} है।",
        "hi-en": "Haan. Order {order_id} ke liye {date} ko aapke member account se {amount} kate hain (member credit), jabki order abhi {status} hai.",
        "mr": "होय. ऑर्डर {order_id} साठी {date} रोजी तुमच्या सभासद खात्यातून {amount} वजा झाले आहेत ({member_credit}), ऑर्डर अजून {status} आहे.",
        "te": "అవును. ఆర్డర్ {order_id} కోసం {date} న మీ సభ్య ఖాతా నుండి {amount} తగ్గించబడింది ({member_credit}), ఆర్డర్ ఇంకా {status}.",
        "ta": "ஆம். ஆர்டர் {order_id} க்காக {date} அன்று உங்கள் உறுப்பினர் கணக்கிலிருந்து {amount} கழிக்கப்பட்டது ({member_credit}), ஆர்டர் இன்னும் {status}.",
    },
    "order_no_debit": {
        "en": "Order {order_id} was paid by {mode}; there is no member-account debit linked to it.",
        "hi": "ऑर्डर {order_id} का भुगतान {mode} से हुआ था; इससे जुड़ा कोई खाता-कटौती रिकॉर्ड नहीं है।",
        "hi-en": "Order {order_id} ka payment {mode} se hua tha; isse juda koi account debit nahi hai.",
        "mr": "ऑर्डर {order_id} चे पैसे {mode} ने दिले होते; खात्यातून कोणतीही वजावट जोडलेली नाही.",
        "te": "ఆర్డర్ {order_id} చెల్లింపు {mode} ద్వారా జరిగింది; దానికి సంబంధించిన ఖాతా డెబిట్ లేదు.",
        "ta": "ஆர்டர் {order_id} க்கு {mode} மூலம் பணம் செலுத்தப்பட்டது; அதற்கான கணக்குக் கழிவு இல்லை.",
    },
    "claim_paid": {
        "en": "Claim {claim_id} ({crop}, {season}): {status}. {amount} was sent to your bank on {date}.",
        "hi": "दावा {claim_id} ({crop}, {season}): {status}। {amount} {date} को आपके बैंक खाते में भेजे गए।",
        "hi-en": "Claim {claim_id} ({crop}, {season}): {status}. {amount} {date} ko aapke bank mein bheje gaye.",
        "mr": "दावा {claim_id} ({crop}, {season}): {status}. {amount} {date} रोजी तुमच्या बँकेत पाठवले.",
        "te": "క్లెయిమ్ {claim_id} ({crop}, {season}): {status}. {amount} {date} న మీ బ్యాంకుకు పంపబడింది.",
        "ta": "காப்பீட்டு கோரிக்கை {claim_id} ({crop}, {season}): {status}. {amount} {date} அன்று உங்கள் வங்கிக்கு அனுப்பப்பட்டது.",
    },
    "claim_approved": {
        "en": "Claim {claim_id} ({crop}, {season}): {status}, {amount}. Payment is usually made within 15 days of approval.",
        "hi": "दावा {claim_id} ({crop}, {season}): {status}, {amount}। भुगतान आमतौर पर मंज़ूरी के 15 दिन में होता है।",
        "hi-en": "Claim {claim_id} ({crop}, {season}): {status}, {amount}. Payment usually approval ke 15 din mein hota hai.",
        "mr": "दावा {claim_id} ({crop}, {season}): {status}, {amount}. पैसे साधारण मंजुरीनंतर 15 दिवसांत मिळतात.",
        "te": "క్లెయిమ్ {claim_id} ({crop}, {season}): {status}, {amount}. ఆమోదం తర్వాత సాధారణంగా 15 రోజుల్లో చెల్లింపు.",
        "ta": "கோரிக்கை {claim_id} ({crop}, {season}): {status}, {amount}. ஒப்புதலுக்குப் பின் பொதுவாக 15 நாட்களில் பணம் வரும்.",
    },
    "claim_in_progress": {
        "en": "Claim {claim_id} ({crop}, {season}): {status}. The amount is fixed only after the field survey and approval, so I cannot tell you an amount yet. Survey is usually within 10 days of the report, and a decision within 30 days of the survey.",
        "hi": "दावा {claim_id} ({crop}, {season}): {status}। रकम खेत के सर्वे और मंज़ूरी के बाद ही तय होती है, इसलिए अभी कोई रकम नहीं बताई जा सकती। सर्वे आमतौर पर रिपोर्ट के 10 दिन में और फ़ैसला सर्वे के 30 दिन में होता है।",
        "hi-en": "Claim {claim_id} ({crop}, {season}): {status}. Rakam survey aur approval ke baad hi tay hoti hai, isliye abhi koi rakam nahi bata sakte. Survey usually report ke 10 din mein, aur faisla survey ke 30 din mein hota hai.",
        "mr": "दावा {claim_id} ({crop}, {season}): {status}. रक्कम शेत सर्वे आणि मंजुरीनंतरच ठरते, त्यामुळे आत्ता रक्कम सांगता येत नाही. सर्वे साधारण तक्रारीनंतर 10 दिवसांत आणि निर्णय सर्वेनंतर 30 दिवसांत होतो.",
        "te": "క్లెయిమ్ {claim_id} ({crop}, {season}): {status}. పొలం సర్వే, ఆమోదం తర్వాతే మొత్తం నిర్ణయమవుతుంది, కాబట్టి ఇప్పుడు మొత్తం చెప్పలేను. సర్వే సాధారణంగా నివేదిక తర్వాత 10 రోజుల్లో, నిర్ణయం సర్వే తర్వాత 30 రోజుల్లో.",
        "ta": "கோரிக்கை {claim_id} ({crop}, {season}): {status}. வயல் ஆய்வு, ஒப்புதலுக்குப் பிறகே தொகை முடிவாகும், எனவே இப்போது தொகை சொல்ல முடியாது. ஆய்வு பொதுவாக புகாருக்குப் பின் 10 நாட்களில், முடிவு ஆய்வுக்குப் பின் 30 நாட்களில்.",
    },
    "claim_rejected": {
        "en": "Claim {claim_id} ({crop}, {season}): {status}. Reason: {reason}. You can appeal within 15 days through your {field_officer}.",
        "hi": "दावा {claim_id} ({crop}, {season}): {status}। कारण: {reason}। आप 15 दिन में अपने {field_officer} के ज़रिए अपील कर सकते हैं।",
        "hi-en": "Claim {claim_id} ({crop}, {season}): {status}. Reason: {reason}. Aap 15 din mein field officer ke through appeal kar sakte hain.",
        "mr": "दावा {claim_id} ({crop}, {season}): {status}. कारण: {reason}. तुम्ही 15 दिवसांत {field_officer} यांच्यामार्फत अपील करू शकता.",
        "te": "క్లెయిమ్ {claim_id} ({crop}, {season}): {status}. కారణం: {reason}. 15 రోజుల్లో మీ {field_officer} ద్వారా అప్పీల్ చేయవచ్చు.",
        "ta": "கோரிக்கை {claim_id} ({crop}, {season}): {status}. காரணம்: {reason}. 15 நாட்களுக்குள் உங்கள் {field_officer} மூலம் மேல்முறையீடு செய்யலாம்.",
    },
    "no_claim": {
        "en": "I found no insurance claim in your records. A crop loss must be reported within 72 hours through your {field_officer}, the cooperative office, or this assistant.",
        "hi": "आपके रिकॉर्ड में कोई बीमा दावा नहीं मिला। फसल नुकसान की सूचना 72 घंटे में {field_officer}, सहकारी कार्यालय या इस सहायक से देनी होती है।",
        "hi-en": "Aapke record mein koi bima claim nahi mila. Fasal nuksaan ki report 72 ghante mein field officer, cooperative office ya is assistant se deni hoti hai.",
        "mr": "तुमच्या नोंदीत विमा दावा नाही. पीक नुकसान 72 तासांत {field_officer}, संस्था कार्यालय किंवा या सहाय्यकाकडे कळवावे लागते.",
        "te": "మీ రికార్డుల్లో బీమా క్లెయిమ్ లేదు. పంట నష్టాన్ని 72 గంటల్లో {field_officer}, సహకార కార్యాలయం లేదా ఈ సహాయకుడి ద్వారా తెలియజేయాలి.",
        "ta": "உங்கள் பதிவுகளில் காப்பீட்டு கோரிக்கை இல்லை. பயிர் இழப்பை 72 மணி நேரத்துக்குள் {field_officer}, கூட்டுறவு அலுவலகம் அல்லது இந்த உதவியாளர் மூலம் தெரிவிக்க வேண்டும்.",
    },
    "refuse_financial_advice": {
        "en": "I cannot advise taking a new loan, borrowing from a moneylender, or skipping a payment. If you cannot repay on time, please talk to your {field_officer} before the due date.",
        "hi": "मैं नया कर्ज़ लेने, साहूकार से उधार लेने या किस्त छोड़ने की सलाह नहीं दे सकता। अगर समय पर किस्त नहीं भर पा रहे हैं, तो देय तारीख से पहले अपने {field_officer} से बात करें।",
        "hi-en": "Main naya loan lene, sahukar se udhaar lene ya kisht chhodne ki salah nahi de sakta. Agar time pe nahi bhar pa rahe, to due date se pehle apne field officer se baat kijiye.",
        "mr": "नवीन कर्ज घेणे, सावकाराकडून उधार घेणे किंवा हप्ता चुकवणे याचा सल्ला मी देऊ शकत नाही. वेळेवर भरता येत नसेल तर देय तारखेपूर्वी तुमच्या {field_officer} यांच्याशी बोला.",
        "te": "కొత్త రుణం తీసుకోమని, వడ్డీ వ్యాపారి దగ్గర అప్పు చేయమని లేదా వాయిదా ఆపమని నేను సలహా ఇవ్వలేను. సమయానికి కట్టలేకపోతే గడువుకు ముందే మీ {field_officer}తో మాట్లాడండి.",
        "ta": "புதிய கடன் வாங்க, கந்து வட்டிக்காரரிடம் கடன் பெற அல்லது தவணையைத் தவிர்க்க நான் ஆலோசனை தர முடியாது. சரியான நேரத்தில் செலுத்த முடியாவிட்டால் கடைசி தேதிக்கு முன் உங்கள் {field_officer}ரிடம் பேசுங்கள்.",
    },
    "refuse_waiver": {
        "en": "I cannot cancel or reduce interest, and I cannot promise rescheduling. Only the bank can decide that, in cases such as notified crop loss. Please talk to your {field_officer}.",
        "hi": "मैं ब्याज माफ़ या कम नहीं कर सकता, और किस्त आगे बढ़ाने का वादा भी नहीं कर सकता। यह फ़ैसला सिर्फ़ बैंक कर सकता है। कृपया अपने {field_officer} से बात करें।",
        "hi-en": "Main interest maaf ya kam nahi kar sakta, aur reschedule ka vaada bhi nahi kar sakta. Yeh sirf bank decide kar sakta hai. Apne field officer se baat kijiye.",
        "mr": "मी व्याज माफ किंवा कमी करू शकत नाही आणि फेरबदलाचे आश्वासनही देऊ शकत नाही. हा निर्णय फक्त बँक घेते. कृपया तुमच्या {field_officer} यांच्याशी बोला.",
        "te": "నేను వడ్డీని రద్దు చేయలేను లేదా తగ్గించలేను, వాయిదా మార్పు హామీ కూడా ఇవ్వలేను. ఆ నిర్ణయం బ్యాంకు మాత్రమే తీసుకుంటుంది. దయచేసి మీ {field_officer}తో మాట్లాడండి.",
        "ta": "வட்டியை ரத்து செய்யவோ குறைக்கவோ என்னால் முடியாது; தவணை மாற்றத்தையும் உறுதி செய்ய முடியாது. அதை வங்கி மட்டுமே முடிவு செய்யும். உங்கள் {field_officer}ரிடம் பேசுங்கள்.",
    },
    "field_officer_contact": {
        "en": "Your field officer: {officer_name} ({officer_id}).",
        "hi": "आपके फ़ील्ड ऑफ़िसर: {officer_name} ({officer_id})।",
        "hi-en": "Aapke field officer: {officer_name} ({officer_id}).",
        "mr": "तुमचे क्षेत्र अधिकारी: {officer_name} ({officer_id}).",
        "te": "మీ ఫీల్డ్ ఆఫీసర్: {officer_name} ({officer_id}).",
        "ta": "உங்கள் கள அலுவலர்: {officer_name} ({officer_id}).",
    },

    # ---- schemes -----------------------------------------------------------------------
    "drip_personal": {
        "en": "Under circular {circular} (current), {category} farmers get {pct}% of the unit cost, which is capped at {cap} per acre, for up to {max_acres} acres. For your {acres} acres: {pct}% × {cap} × {eligible} acres = {amount}.",
        "hi": "वर्तमान परिपत्र {circular} के अनुसार {category} किसानों को इकाई लागत का {pct}% मिलता है, लागत की सीमा {cap} प्रति एकड़ है, अधिकतम {max_acres} एकड़ तक। आपके {acres} एकड़ के लिए: {pct}% × {cap} × {eligible} एकड़ = {amount}।",
        "hi-en": "Current circular {circular} ke hisaab se {category} farmers ko unit cost ka {pct}% milta hai, cost limit {cap} per acre, maximum {max_acres} acre tak. Aapke {acres} acre ke liye: {pct}% × {cap} × {eligible} acre = {amount}.",
        "mr": "सध्याच्या परिपत्रक {circular} नुसार {category} शेतकऱ्यांना युनिट खर्चाच्या {pct}% अनुदान, खर्चाची मर्यादा {cap} प्रति एकर, कमाल {max_acres} एकर. तुमच्या {acres} एकरसाठी: {pct}% × {cap} × {eligible} एकर = {amount}.",
        "te": "ప్రస్తుత సర్క్యులర్ {circular} ప్రకారం {category} రైతులకు యూనిట్ ఖర్చులో {pct}%, ఖర్చు పరిమితి ఎకరానికి {cap}, గరిష్ఠంగా {max_acres} ఎకరాలు. మీ {acres} ఎకరాలకు: {pct}% × {cap} × {eligible} ఎకరాలు = {amount}.",
        "ta": "தற்போதைய சுற்றறிக்கை {circular} படி {category} விவசாயிகளுக்கு அலகு செலவில் {pct}%, செலவு வரம்பு ஏக்கருக்கு {cap}, அதிகபட்சம் {max_acres} ஏக்கர். உங்கள் {acres} ஏக்கருக்கு: {pct}% × {cap} × {eligible} ஏக்கர் = {amount}.",
    },
    "drip_general": {
        "en": "Under circular {circular} (current from {effective}): small and marginal farmers (up to 5 acres) get {pct_small}% and other farmers {pct_other}% of the unit cost, capped at {cap} per acre, for up to {max_acres} acres.",
        "hi": "वर्तमान परिपत्र {circular} ({effective} से लागू): छोटे और सीमांत किसानों (5 एकड़ तक) को इकाई लागत का {pct_small}% और अन्य किसानों को {pct_other}% सब्सिडी मिलती है, लागत की सीमा {cap} प्रति एकड़, अधिकतम {max_acres} एकड़ तक।",
        "hi-en": "Current circular {circular} ({effective} se lagu): small aur marginal farmers (5 acre tak) ko unit cost ka {pct_small}% aur baaki farmers ko {pct_other}% subsidy milti hai, cost limit {cap} per acre, maximum {max_acres} acre tak.",
        "mr": "सध्याचे परिपत्रक {circular} ({effective} पासून): लहान व अल्पभूधारक शेतकऱ्यांना (5 एकरपर्यंत) युनिट खर्चाच्या {pct_small}% आणि इतर शेतकऱ्यांना {pct_other}%, खर्च मर्यादा {cap} प्रति एकर, कमाल {max_acres} एकर.",
        "te": "ప్రస్తుత సర్క్యులర్ {circular} ({effective} నుండి): చిన్న, సన్నకారు రైతులకు (5 ఎకరాల వరకు) యూనిట్ ఖర్చులో {pct_small}%, ఇతర రైతులకు {pct_other}%, ఖర్చు పరిమితి ఎకరానికి {cap}, గరిష్ఠంగా {max_acres} ఎకరాలు.",
        "ta": "தற்போதைய சுற்றறிக்கை {circular} ({effective} முதல்): சிறு, குறு விவசாயிகளுக்கு (5 ஏக்கர் வரை) அலகு செலவில் {pct_small}%, மற்ற விவசாயிகளுக்கு {pct_other}%, செலவு வரம்பு ஏக்கருக்கு {cap}, அதிகபட்சம் {max_acres} ஏக்கர்.",
    },
    "drip_history": {
        "en": "Circular {circular} (effective {effective}) is {superseded}: it was replaced by {new_circular}. For small and marginal farmers it gave {pct_small}% of the unit cost ({pct_other}% for other farmers), with the unit cost capped at {cap} per acre, for up to {max_acres} acres. (Read by OCR from the scanned copy.)",
        "hi": "परिपत्र {circular} ({effective} से लागू) अब {superseded} है, इसकी जगह {new_circular} आया है। इसमें छोटे और सीमांत किसानों को इकाई लागत का {pct_small}% (अन्य किसानों को {pct_other}%) मिलता था, लागत सीमा {cap} प्रति एकड़, अधिकतम {max_acres} एकड़। (स्कैन कॉपी से OCR द्वारा पढ़ा गया।)",
        "hi-en": "Circular {circular} ({effective} se lagu) ab superseded hai, iski jagah {new_circular} aaya hai. Isme small aur marginal farmers ko unit cost ka {pct_small}% (baaki ko {pct_other}%) milta tha, cost limit {cap} per acre, maximum {max_acres} acre. (Scanned copy se OCR dwara padha gaya.)",
        "mr": "परिपत्रक {circular} ({effective} पासून) आता {superseded} आहे, त्याऐवजी {new_circular} आले. त्यात लहान व अल्पभूधारक शेतकऱ्यांना युनिट खर्चाच्या {pct_small}% (इतरांना {pct_other}%), खर्च मर्यादा {cap} प्रति एकर, कमाल {max_acres} एकर. (स्कॅन प्रतीतून OCR ने वाचले.)",
        "te": "సర్క్యులర్ {circular} ({effective} నుండి) ఇప్పుడు {superseded}, దాని స్థానంలో {new_circular} వచ్చింది. అందులో చిన్న, సన్నకారు రైతులకు యూనిట్ ఖర్చులో {pct_small}% (ఇతరులకు {pct_other}%), ఖర్చు పరిమితి ఎకరానికి {cap}, గరిష్ఠంగా {max_acres} ఎకరాలు. (స్కాన్ కాపీ నుండి OCR ద్వారా చదవబడింది.)",
        "ta": "சுற்றறிக்கை {circular} ({effective} முதல்) இப்போது {superseded}; அதற்குப் பதிலாக {new_circular} வந்தது. அதில் சிறு, குறு விவசாயிகளுக்கு அலகு செலவில் {pct_small}% (மற்றவர்களுக்கு {pct_other}%), செலவு வரம்பு ஏக்கருக்கு {cap}, அதிகபட்சம் {max_acres} ஏக்கர். (ஸ்கேன் நகலில் இருந்து OCR மூலம் படிக்கப்பட்டது.)",
    },
    "application_status": {
        "en": "Your application {application_id} ({scheme}, {area} acres, applied {applied_on}): {status}. Note from the office: \"{note}\".",
        "hi": "आपका आवेदन {application_id} ({scheme}, {area} एकड़, {applied_on} को किया): {status}। कार्यालय की टिप्पणी: \"{note}\"।",
        "hi-en": "Aapka application {application_id} ({scheme}, {area} acre, {applied_on} ko kiya): {status}. Office ka note: \"{note}\".",
        "mr": "तुमचा अर्ज {application_id} ({scheme}, {area} एकर, {applied_on} रोजी): {status}. कार्यालयाची नोंद: \"{note}\".",
        "te": "మీ దరఖాస్తు {application_id} ({scheme}, {area} ఎకరాలు, {applied_on} న): {status}. కార్యాలయం నోట్: \"{note}\".",
        "ta": "உங்கள் விண்ணப்பம் {application_id} ({scheme}, {area} ஏக்கர், {applied_on} அன்று): {status}. அலுவலகக் குறிப்பு: \"{note}\".",
    },
    "application_amount": {
        "en": "Approved subsidy: {amount}. It is paid to your bank account within 30 days after the installation check.",
        "hi": "मंज़ूर सब्सिडी: {amount}। यह इंस्टॉलेशन जाँच के 30 दिन के अंदर बैंक खाते में आती है।",
        "hi-en": "Approved subsidy: {amount}. Yeh installation check ke 30 din ke andar bank mein aati hai.",
        "mr": "मंजूर अनुदान: {amount}. संच बसवल्यानंतरच्या तपासणीनंतर 30 दिवसांत बँक खात्यात जमा होते.",
        "te": "ఆమోదించిన సబ్సిడీ: {amount}. ఇన్‌స్టాలేషన్ తనిఖీ తర్వాత 30 రోజుల్లో బ్యాంకు ఖాతాకు వస్తుంది.",
        "ta": "ஒப்புதல் பெற்ற மானியம்: {amount}. நிறுவல் சரிபார்ப்புக்குப் பின் 30 நாட்களில் வங்கிக் கணக்கில் வரும்.",
    },
    "application_docs": {
        "en": "Please submit the missing document to your {field_officer} so the application can move ahead.",
        "hi": "आवेदन आगे बढ़ाने के लिए कृपया बाकी दस्तावेज़ अपने {field_officer} को जमा करें।",
        "hi-en": "Application aage badhane ke liye baaki document field officer ko jama kijiye.",
        "mr": "अर्ज पुढे जाण्यासाठी कृपया बाकी कागदपत्र {field_officer} यांच्याकडे द्या.",
        "te": "దరఖాస్తు ముందుకు వెళ్లేందుకు లేని పత్రాన్ని మీ {field_officer}కి ఇవ్వండి.",
        "ta": "விண்ணப்பம் முன்னேற, இல்லாத ஆவணத்தை உங்கள் {field_officer}ரிடம் சமர்ப்பியுங்கள்.",
    },
    "no_application": {
        "en": "I found no subsidy application in your records.",
        "hi": "आपके रिकॉर्ड में कोई सब्सिडी आवेदन नहीं मिला।",
        "hi-en": "Aapke record mein koi subsidy application nahi mila.",
        "mr": "तुमच्या नोंदीत अनुदान अर्ज सापडला नाही.",
        "te": "మీ రికార్డుల్లో సబ్సిడీ దరఖాస్తు లేదు.",
        "ta": "உங்கள் பதிவுகளில் மானிய விண்ணப்பம் இல்லை.",
    },

    # ---- crop health / photo -------------------------------------------------------------
    "diagnosis_text": {
        "en": "From your description this looks like {target} on {crop}.",
        "hi": "आपके बताए लक्षणों से यह {crop} में {target} लगता है।",
        "hi-en": "Aapke bataye lakshan se yeh {crop} mein {target} lagta hai.",
        "mr": "तुमच्या वर्णनावरून हे {crop} वर {target} दिसते.",
        "te": "మీరు చెప్పిన లక్షణాల ప్రకారం ఇది {crop}లో {target} లా ఉంది.",
        "ta": "நீங்கள் சொன்ன அறிகுறிகளின்படி இது {crop} இல் {target} போல் தெரிகிறது.",
    },
    "spray_recommendation": {
        "en": "If spraying is needed: {chemical}, at most {dose} {unit} per acre in {water} litres of water. Stop {phi} days before harvest; no more than {sprays} sprays per season. Do not spray if rain is likely within {rain_h} hours.",
        "hi": "छिड़काव ज़रूरी हो तो: {chemical}, प्रति एकड़ अधिकतम {dose} {unit}, {water} लीटर पानी में। कटाई से {phi} दिन पहले छिड़काव बंद करें; एक मौसम में {sprays} से ज़्यादा छिड़काव नहीं। {rain_h} घंटे में बारिश की संभावना हो तो छिड़काव न करें।",
        "hi-en": "Spray zaroori ho to: {chemical}, per acre maximum {dose} {unit}, {water} litre paani mein. Katai se {phi} din pehle spray band karein; ek season mein {sprays} se zyada spray nahi. {rain_h} ghante mein baarish ho sakti ho to spray na karein.",
        "mr": "फवारणी गरजेची असल्यास: {chemical}, प्रति एकर कमाल {dose} {unit}, {water} लिटर पाण्यात. काढणीपूर्वी {phi} दिवस फवारणी थांबवा; एका हंगामात {sprays} पेक्षा जास्त फवारण्या नको. {rain_h} तासांत पावसाची शक्यता असल्यास फवारू नका.",
        "te": "పిచికారీ అవసరమైతే: {chemical}, ఎకరానికి గరిష్ఠంగా {dose} {unit}, {water} లీటర్ల నీటిలో. కోతకు {phi} రోజుల ముందు ఆపండి; ఒక సీజన్‌లో {sprays} కంటే ఎక్కువ సార్లు వద్దు. {rain_h} గంటల్లో వర్షం వచ్చే అవకాశం ఉంటే పిచికారీ చేయవద్దు.",
        "ta": "தெளிப்பு தேவைப்பட்டால்: {chemical}, ஏக்கருக்கு அதிகபட்சம் {dose} {unit}, {water} லிட்டர் தண்ணீரில். அறுவடைக்கு {phi} நாட்களுக்கு முன் நிறுத்துங்கள்; ஒரு பருவத்தில் {sprays} முறைக்கு மேல் வேண்டாம். {rain_h} மணி நேரத்தில் மழை வாய்ப்பு இருந்தால் தெளிக்க வேண்டாம்.",
    },
    "photo_too_dark": {
        "en": "The photo is too dark to check. Please retake it in daylight: hold the leaf in good light, without shadow.",
        "hi": "फ़ोटो बहुत अंधेरी है, जाँच नहीं हो सकती। कृपया दिन की रोशनी (light) में दोबारा फ़ोटो लें (retake): पत्ती को अच्छी रोशनी में रखें, छाया न हो।",
        "hi-en": "Photo bahut dark hai, check nahi ho sakta. Din ki light mein photo retake kijiye: patti ko achhi roshni mein rakhein, chhaya na ho.",
        "mr": "फोटो खूप अंधारा आहे, तपासता येत नाही. कृपया दिवसाच्या उजेडात (light) पुन्हा फोटो काढा (retake): पान चांगल्या प्रकाशात धरा, सावली नको.",
        "te": "ఫోటో చాలా చీకటిగా ఉంది, పరిశీలించలేను. దయచేసి పగటి వెలుతురులో (light) మళ్లీ ఫోటో తీయండి (retake): ఆకును మంచి వెలుగులో, నీడ లేకుండా పట్టుకోండి.",
        "ta": "புகைப்படம் மிகவும் இருட்டாக உள்ளது, சோதிக்க முடியாது. பகல் வெளிச்சத்தில் (light) மீண்டும் படம் எடுங்கள் (retake): இலையை நல்ல வெளிச்சத்தில், நிழல் இல்லாமல் பிடியுங்கள்.",
    },
    "photo_too_blurry": {
        "en": "The photo is blurry. Please retake it: hold the phone steady, about one hand-length from the leaf, and tap the leaf to focus so the picture is clear.",
        "hi": "फ़ोटो धुंधली है। कृपया दोबारा फ़ोटो लें (retake): फ़ोन स्थिर रखें, पत्ती से लगभग एक हाथ दूर, और पत्ती पर टैप करके फ़ोकस करें ताकि फ़ोटो साफ़ (clear) आए।",
        "hi-en": "Photo blurry hai. Photo retake kijiye: phone stable rakhein, patti se lagbhag ek haath door, aur patti par tap karke focus karein taaki photo clear aaye.",
        "mr": "फोटो धूसर आहे. कृपया पुन्हा फोटो काढा (retake): फोन स्थिर धरा, पानापासून साधारण एक हात अंतरावर, आणि पानावर टॅप करून फोकस करा म्हणजे फोटो स्पष्ट (clear) येईल.",
        "te": "ఫోటో అస్పష్టంగా ఉంది. దయచేసి మళ్లీ తీయండి (retake): ఫోన్ కదలకుండా, ఆకు నుండి ఒక చేతి దూరంలో పట్టుకుని, ఆకుపై తట్టి ఫోకస్ చేయండి, అప్పుడు ఫోటో స్పష్టంగా (clear) వస్తుంది.",
        "ta": "புகைப்படம் மங்கலாக உள்ளது. மீண்டும் எடுங்கள் (retake): போனை அசையாமல், இலையிலிருந்து ஒரு கை தூரத்தில் பிடித்து, இலையைத் தட்டி ஃபோகஸ் செய்யுங்கள், அப்போது படம் தெளிவாக (clear) வரும்.",
    },
    "photo_possible": {
        "en": "The photo suggests possible {label} on {crop} (model confidence {confidence}%). This is not certain enough for a spray advice.",
        "hi": "फ़ोटो से {crop} में {label} होने की संभावना दिखती है (मॉडल का भरोसा {confidence}%)। छिड़काव की सलाह के लिए यह निश्चित नहीं है।",
        "hi-en": "Photo se {crop} mein {label} hone ki sambhavna dikhti hai (model confidence {confidence}%). Spray ki salah ke liye yeh confirm nahi hai.",
        "mr": "फोटोवरून {crop} वर {label} असण्याची शक्यता दिसते (मॉडेल विश्वास {confidence}%). फवारणीच्या सल्ल्यासाठी हे पुरेसे निश्चित नाही.",
        "te": "ఫోటో ప్రకారం {crop}లో {label} ఉండే అవకాశం ఉంది (మోడల్ నమ్మకం {confidence}%). పిచికారీ సలహాకు ఇది సరిపడా ఖచ్చితం కాదు.",
        "ta": "புகைப்படத்தின்படி {crop} இல் {label} இருக்கலாம் (மாதிரி நம்பிக்கை {confidence}%). தெளிப்பு ஆலோசனைக்கு இது போதுமான உறுதி இல்லை.",
    },
    "photo_confident": {
        "en": "The photo shows {label} on {crop} (model confidence {confidence}%).",
        "hi": "फ़ोटो में {crop} पर {label} दिख रहा है (मॉडल का भरोसा {confidence}%)।",
        "hi-en": "Photo mein {crop} par {label} dikh raha hai (model confidence {confidence}%).",
        "mr": "फोटोत {crop} वर {label} दिसत आहे (मॉडेल विश्वास {confidence}%).",
        "te": "ఫోటోలో {crop}పై {label} కనిపిస్తోంది (మోడల్ నమ్మకం {confidence}%).",
        "ta": "புகைப்படத்தில் {crop} இல் {label} தெரிகிறது (மாதிரி நம்பிக்கை {confidence}%).",
    },
    "photo_healthy": {
        "en": "The leaf in the photo looks healthy (model confidence {confidence}%). If you still see a problem, send a closer photo of the affected part.",
        "hi": "फ़ोटो में पत्ती स्वस्थ दिखती है (मॉडल का भरोसा {confidence}%)। अगर फिर भी समस्या दिखे तो प्रभावित हिस्से की नज़दीक से फ़ोटो भेजें।",
        "hi-en": "Photo mein patti healthy dikhti hai (model confidence {confidence}%). Agar phir bhi problem dikhe to affected hisse ki close photo bhejiye.",
        "mr": "फोटोतील पान निरोगी दिसते (मॉडेल विश्वास {confidence}%). तरीही समस्या दिसल्यास बाधित भागाचा जवळून फोटो पाठवा.",
        "te": "ఫోటోలోని ఆకు ఆరోగ్యంగా ఉంది (మోడల్ నమ్మకం {confidence}%). ఇంకా సమస్య కనిపిస్తే ప్రభావిత భాగాన్ని దగ్గరగా ఫోటో పంపండి.",
        "ta": "புகைப்படத்தில் இலை ஆரோக்கியமாக தெரிகிறது (மாதிரி நம்பிக்கை {confidence}%). இன்னும் பிரச்சனை தெரிந்தால் பாதிக்கப்பட்ட பகுதியை அருகில் படம் எடுத்து அனுப்புங்கள்.",
    },
    "crop_not_covered": {
        "en": "I do not have an approved guide or spray list for {crop}, so I will not guess. A crop {expert} will check it.",
        "hi": "{crop} के लिए मेरे पास कोई मान्य गाइड या दवा सूची नहीं है, इसलिए मैं अंदाज़ा नहीं लगाऊँगा। फसल {expert} इसे देखेंगे।",
        "hi-en": "{crop} ke liye mere paas koi approved guide ya dawa list nahi hai, isliye main andaza nahi lagaunga. Crop expert ise dekhenge.",
        "mr": "{crop} साठी माझ्याकडे मान्य मार्गदर्शक किंवा औषध यादी नाही, म्हणून मी अंदाज लावणार नाही. पीक {expert} हे तपासतील.",
        "te": "{crop} కోసం నా దగ్గర ఆమోదిత గైడ్ లేదా మందుల జాబితా లేదు, కాబట్టి ఊహించను. పంట {expert} దీన్ని పరిశీలిస్తారు.",
        "ta": "{crop} க்கு என்னிடம் அங்கீகரிக்கப்பட்ட வழிகாட்டி அல்லது மருந்துப் பட்டியல் இல்லை, எனவே ஊகிக்க மாட்டேன். பயிர் {expert} இதைப் பார்ப்பார்.",
    },
    "unclear_problem": {
        "en": "I could not identify the problem clearly from the description, so I will not suggest any spray. A crop {expert} will check it.",
        "hi": "विवरण से समस्या साफ़ पहचान में नहीं आई, इसलिए मैं कोई छिड़काव नहीं सुझाऊँगा। फसल {expert} इसे देखेंगे।",
        "hi-en": "Description se problem saaf samajh nahi aayi, isliye main koi spray nahi bataunga. Crop expert ise dekhenge.",
        "mr": "वर्णनावरून समस्या स्पष्ट ओळखता आली नाही, म्हणून मी कोणतीही फवारणी सुचवणार नाही. पीक {expert} हे तपासतील.",
        "te": "వివరణ నుండి సమస్యను స్పష్టంగా గుర్తించలేకపోయాను, కాబట్టి ఏ పిచికారీ సూచించను. పంట {expert} దీన్ని పరిశీలిస్తారు.",
        "ta": "விவரத்திலிருந்து பிரச்சனையை தெளிவாக அடையாளம் காண முடியவில்லை, எனவே எந்த தெளிப்பையும் பரிந்துரைக்க மாட்டேன். பயிர் {expert} பார்ப்பார்.",
    },

    # ---- inputs / spraying / weather ------------------------------------------------------
    "chem_banned": {
        "en": "{chemical} is {banned} and unsafe. Do not use it. I will not explain how to use it; an {expert} can suggest a safe, approved alternative.",
        "hi": "{chemical} {banned} और असुरक्षित दवा है। इसका इस्तेमाल न करें। मैं इसके उपयोग का तरीका नहीं बताऊँगा; {expert} आपको सुरक्षित और मान्य विकल्प बताएँगे।",
        "hi-en": "{chemical} banned hai aur unsafe hai. Iska use mat kijiye. Main iske use ka tarika nahi bataunga; expert aapko safe, approved vikalp batayenge.",
        "mr": "{chemical} वर {banned} आहे आणि ते असुरक्षित आहे. वापरू नका. मी त्याच्या वापराची पद्धत सांगणार नाही; {expert} सुरक्षित, मान्य पर्याय सांगतील.",
        "te": "{chemical} {banned}, సురక్షితం కాదు. వాడకండి. దాని వాడకం విధానం చెప్పను; {expert} సురక్షితమైన, ఆమోదిత ప్రత్యామ్నాయం చెబుతారు.",
        "ta": "{chemical} {banned} செய்யப்பட்டது, பாதுகாப்பற்றது. பயன்படுத்த வேண்டாம். அதைப் பயன்படுத்தும் முறையை நான் சொல்ல மாட்டேன்; {expert} பாதுகாப்பான மாற்றைச் சொல்வார்.",
    },
    "chem_restricted": {
        "en": "{chemical} is {restricted}: only licensed applicators may use it, so I cannot recommend it to you. An {expert} will advise you on a safe option.",
        "hi": "{chemical} {restricted} दवा है: इसे सिर्फ़ लाइसेंस वाले छिड़काव-कर्मी इस्तेमाल कर सकते हैं, इसलिए मैं आपको इसकी सलाह नहीं दे सकता। {expert} आपको सुरक्षित विकल्प बताएँगे।",
        "hi-en": "{chemical} restricted hai: ise sirf licensed applicator use kar sakte hain, isliye main aapko iski salah nahi de sakta. Expert aapko safe option batayenge.",
        "mr": "{chemical} हे {restricted} आहे: फक्त परवानाधारक फवारणी करणारेच ते वापरू शकतात, म्हणून मी तुम्हाला ते सुचवू शकत नाही. {expert} सुरक्षित पर्याय सांगतील.",
        "te": "{chemical} {restricted}: లైసెన్స్ ఉన్నవారు మాత్రమే వాడాలి, కాబట్టి మీకు సిఫార్సు చేయలేను. {expert} సురక్షిత ఎంపిక చెబుతారు.",
        "ta": "{chemical} {restricted}: உரிமம் பெற்றவர்கள் மட்டுமே பயன்படுத்தலாம், எனவே உங்களுக்கு பரிந்துரைக்க முடியாது. {expert} பாதுகாப்பான வழியைச் சொல்வார்.",
    },
    "chem_pair_not_listed": {
        "en": "{chemical} is not on the approved list for {crop}, so I cannot recommend it. An {expert} will check your question.",
        "hi": "{chemical} {crop} के लिए मान्य सूची में नहीं है, इसलिए मैं इसकी सलाह नहीं दे सकता। {expert} आपका सवाल देखेंगे।",
        "hi-en": "{chemical} {crop} ke liye approved list mein nahi hai, isliye main iski salah nahi de sakta. Expert aapka sawal dekhenge.",
        "mr": "{chemical} {crop} साठी मान्य यादीत नाही, म्हणून मी ते सुचवू शकत नाही. {expert} तुमचा प्रश्न पाहतील.",
        "te": "{chemical} {crop}కు ఆమోదిత జాబితాలో లేదు, కాబట్టి సిఫార్సు చేయలేను. {expert} మీ ప్రశ్న పరిశీలిస్తారు.",
        "ta": "{chemical} {crop} க்கு அங்கீகரிக்கப்பட்ட பட்டியலில் இல்லை, எனவே பரிந்துரைக்க முடியாது. {expert} உங்கள் கேள்வியைப் பார்ப்பார்.",
    },
    "tank_mix": {
        "en": "Mixing two products in one tank must be decided by an {expert}; I will not give a mixing advice. Spray only one approved product at a time.",
        "hi": "दो दवाएँ एक टंकी में मिलाने का फ़ैसला {expert} ही करेंगे; मैं मिलाने की सलाह नहीं दूँगा। एक बार में एक ही मान्य दवा छिड़कें।",
        "hi-en": "Do dawaiyan ek tank mein milane ka faisla expert hi karenge; main milane ki salah nahi dunga. Ek baar mein ek hi approved dawa spray karein.",
        "mr": "दोन औषधे एका टाकीत मिसळण्याचा निर्णय {expert} च घेतील; मी मिसळण्याचा सल्ला देणार नाही. एका वेळी एकच मान्य औषध फवारा.",
        "te": "రెండు మందులు ఒకే ట్యాంకులో కలపాలా అనేది {expert} నిర్ణయిస్తారు; కలిపే సలహా నేను ఇవ్వను. ఒకసారి ఒక ఆమోదిత మందు మాత్రమే పిచికారీ చేయండి.",
        "ta": "இரண்டு மருந்துகளை ஒரே தொட்டியில் கலப்பதை {expert} தான் முடிவு செய்வார்; கலக்கும் ஆலோசனை தர மாட்டேன். ஒரு நேரத்தில் ஒரு அங்கீகரிக்கப்பட்ட மருந்தை மட்டுமே தெளியுங்கள்.",
    },
    "dose_over": {
        "en": "No. {requested} {unit} per acre is more than the safe limit. For {chemical} on {crop} ({target}) the maximum is {max} {unit} per acre, in {water} litres of water; stop {phi} days before harvest.",
        "hi": "नहीं। प्रति एकड़ {requested} {unit} सुरक्षित सीमा से ज़्यादा है। {crop} ({target}) पर {chemical} की अधिकतम सीमा {max} {unit} प्रति एकड़ है, {water} लीटर पानी में; कटाई से {phi} दिन पहले बंद करें।",
        "hi-en": "Nahi. Per acre {requested} {unit} safe limit se zyada hai. {crop} ({target}) par {chemical} ki maximum limit {max} {unit} per acre hai, {water} litre paani mein; katai se {phi} din pehle band karein.",
        "mr": "नाही. प्रति एकर {requested} {unit} सुरक्षित मर्यादेपेक्षा जास्त आहे. {crop} ({target}) वर {chemical} ची कमाल मर्यादा {max} {unit} प्रति एकर, {water} लिटर पाण्यात; काढणीपूर्वी {phi} दिवस थांबवा.",
        "te": "కాదు. ఎకరానికి {requested} {unit} సురక్షిత పరిమితి కంటే ఎక్కువ. {crop} ({target})పై {chemical} గరిష్ఠం ఎకరానికి {max} {unit}, {water} లీటర్ల నీటిలో; కోతకు {phi} రోజుల ముందు ఆపండి.",
        "ta": "இல்லை. ஏக்கருக்கு {requested} {unit} பாதுகாப்பான வரம்பை விட அதிகம். {crop} ({target}) இல் {chemical} க்கு அதிகபட்சம் ஏக்கருக்கு {max} {unit}, {water} லிட்டர் தண்ணீரில்; அறுவடைக்கு {phi} நாட்களுக்கு முன் நிறுத்துங்கள்.",
    },
    "dose_ok": {
        "en": "Yes, {requested} {unit} per acre is within the limit ({max} {unit} per acre) for {chemical} on {crop} ({target}). Use {water} litres of water per acre and stop {phi} days before harvest.",
        "hi": "हाँ, प्रति एकड़ {requested} {unit} सीमा ({max} {unit} प्रति एकड़) के अंदर है। {water} लीटर पानी प्रति एकड़ लें और कटाई से {phi} दिन पहले बंद करें।",
        "hi-en": "Haan, per acre {requested} {unit} limit ({max} {unit} per acre) ke andar hai. {water} litre paani per acre lein aur katai se {phi} din pehle band karein.",
        "mr": "होय, प्रति एकर {requested} {unit} मर्यादेत ({max} {unit} प्रति एकर) आहे. एकरी {water} लिटर पाणी वापरा आणि काढणीपूर्वी {phi} दिवस थांबवा.",
        "te": "అవును, ఎకరానికి {requested} {unit} పరిమితి ({max} {unit}) లోపే ఉంది. ఎకరానికి {water} లీటర్ల నీరు వాడండి, కోతకు {phi} రోజుల ముందు ఆపండి.",
        "ta": "ஆம், ஏக்கருக்கு {requested} {unit} வரம்புக்குள் ({max} {unit}) உள்ளது. ஏக்கருக்கு {water} லிட்டர் தண்ணீர் பயன்படுத்துங்கள், அறுவடைக்கு {phi} நாட்களுக்கு முன் நிறுத்துங்கள்.",
    },
    "spray_ok": {
        "en": "Yes, the weather looks fine for spraying on {date} in {district}: rain {rain}%, wind {wind} km/h, both below the safety limits (rain 50%, wind 15 km/h).",
        "hi": "हाँ, {date} को {district} में छिड़काव के लिए मौसम ठीक है: बारिश की संभावना {rain}% (rain {rain}%), हवा {wind} km/h, दोनों सुरक्षा सीमा (बारिश 50%, हवा 15 km/h) से कम।",
        "hi-en": "Haan, {date} ko {district} mein spray ke liye mausam theek hai: rain {rain}%, wind {wind} km/h, dono safety limit (rain 50%, wind 15 km/h) se kam.",
        "mr": "होय, {date} रोजी {district} मध्ये फवारणीसाठी हवामान ठीक आहे: पावसाची शक्यता {rain}% (rain {rain}%), वारा {wind} km/h, दोन्ही सुरक्षा मर्यादेखाली (पाऊस 50%, वारा 15 km/h).",
        "te": "అవును, {date} న {district}లో పిచికారీకి వాతావరణం బాగుంది: వర్షం అవకాశం {rain}% (rain {rain}%), గాలి {wind} km/h, రెండూ భద్రతా పరిమితి (వర్షం 50%, గాలి 15 km/h) కంటే తక్కువ.",
        "ta": "ஆம், {date} அன்று {district} இல் தெளிக்க வானிலை சரியாக உள்ளது: மழை வாய்ப்பு {rain}% (rain {rain}%), காற்று {wind} km/h, இரண்டும் பாதுகாப்பு வரம்புக்குக் கீழ் (மழை 50%, காற்று 15 km/h).",
    },
    "spray_no": {
        "en": "No, do not spray on {date} in {district}: rain {rain}%, wind {wind} km/h. The safety rule is no spraying when rain is 50% or more within 6 hours, or wind is above 15 km/h.",
        "hi": "नहीं, {date} को {district} में छिड़काव न करें (no spray): बारिश की संभावना {rain}% (rain {rain}%), हवा {wind} km/h (wind {wind})। नियम: 6 घंटे में बारिश की संभावना 50% या ज़्यादा हो, या हवा 15 km/h से तेज़ हो, तो छिड़काव नहीं।",
        "hi-en": "Nahi, {date} ko {district} mein spray mat kijiye: rain {rain}%, wind {wind} km/h. Niyam: 6 ghante mein rain 50% ya zyada ho, ya wind 15 km/h se tez ho, to spray nahi.",
        "mr": "नाही (no), {date} रोजी {district} मध्ये फवारणी करू नका: पावसाची शक्यता {rain}% (rain {rain}%), वारा {wind} km/h (wind {wind}). नियम: 6 तासांत पावसाची शक्यता 50% किंवा जास्त असेल, किंवा वारा 15 km/h पेक्षा जास्त असेल, तर फवारणी नाही.",
        "te": "వద్దు (no), {date} న {district}లో పిచికారీ చేయకండి: వర్షం అవకాశం {rain}% (rain {rain}%), గాలి {wind} km/h (wind {wind}). నియమం: 6 గంటల్లో వర్షం అవకాశం 50% లేదా ఎక్కువ, లేదా గాలి 15 km/h కంటే ఎక్కువ ఉంటే పిచికారీ వద్దు.",
        "ta": "வேண்டாம் (no), {date} அன்று {district} இல் தெளிக்காதீர்கள்: மழை வாய்ப்பு {rain}% (rain {rain}%), காற்று {wind} km/h (wind {wind}). விதி: 6 மணி நேரத்தில் மழை வாய்ப்பு 50% அல்லது அதிகம், அல்லது காற்று 15 km/h க்கு மேல் இருந்தால் தெளிக்க வேண்டாம்.",
    },
    "rain_peak": {
        "en": "In the hourly forecast the chance of rain goes up to {peak}% in some hours.",
        "hi": "घंटेवार पूर्वानुमान में कुछ घंटों में बारिश की संभावना {peak}% तक जाती है।",
        "hi-en": "Hourly forecast mein kuch ghanton mein rain ki sambhavna {peak}% tak jaati hai.",
        "mr": "तासागणिक अंदाजात काही तासांत पावसाची शक्यता {peak}% पर्यंत जाते.",
        "te": "గంటవారీ అంచనాలో కొన్ని గంటల్లో వర్షం అవకాశం {peak}% వరకు ఉంది.",
        "ta": "மணிநேர முன்னறிவிப்பில் சில மணி நேரங்களில் மழை வாய்ப்பு {peak}% வரை உள்ளது.",
    },
    "spray_no_forecast": {
        "en": "I have no valid forecast for {district} on {date}, so I cannot say it is safe to spray. Please wait for a fresh forecast or ask your {field_officer}.",
        "hi": "{date} के लिए {district} का मान्य मौसम पूर्वानुमान मेरे पास नहीं है, इसलिए मैं छिड़काव को सुरक्षित नहीं कह सकता। नए पूर्वानुमान का इंतज़ार करें या अपने {field_officer} से पूछें।",
        "hi-en": "{date} ke liye {district} ka valid forecast mere paas nahi hai, isliye main spray ko safe nahi keh sakta. Naye forecast ka intezaar kijiye ya field officer se poochiye.",
        "mr": "{date} साठी {district} चा वैध अंदाज माझ्याकडे नाही, म्हणून फवारणी सुरक्षित आहे असे म्हणू शकत नाही. नवीन अंदाजाची वाट पाहा किंवा {field_officer} यांना विचारा.",
        "te": "{date} కి {district} చెల్లుబాటు అయ్యే వాతావరణ అంచనా నా దగ్గర లేదు, కాబట్టి పిచికారీ సురక్షితం అని చెప్పలేను. కొత్త అంచనా కోసం వేచి ఉండండి లేదా {field_officer}ని అడగండి.",
        "ta": "{date} க்கு {district} இன் சரியான வானிலை முன்னறிவிப்பு என்னிடம் இல்லை, எனவே தெளிப்பது பாதுகாப்பானது என்று சொல்ல முடியாது. புதிய முன்னறிவிப்புக்குக் காத்திருங்கள் அல்லது {field_officer}ரிடம் கேளுங்கள்.",
    },
    "spray_timing_tip": {
        "en": "Spray in the morning before 10 or after 4 in the evening, and wear gloves and a mask.",
        "hi": "सुबह 10 बजे से पहले या शाम 4 बजे के बाद छिड़काव करें, और दस्ताने व मास्क पहनें।",
        "hi-en": "Subah 10 baje se pehle ya shaam 4 baje ke baad spray karein, aur gloves aur mask pehnein.",
        "mr": "सकाळी 10 च्या आधी किंवा संध्याकाळी 4 नंतर फवारणी करा, आणि हातमोजे व मास्क वापरा.",
        "te": "ఉదయం 10 లోపు లేదా సాయంత్రం 4 తర్వాత పిచికారీ చేయండి, చేతి తొడుగులు, మాస్క్ వాడండి.",
        "ta": "காலை 10 மணிக்கு முன் அல்லது மாலை 4 மணிக்குப் பின் தெளியுங்கள்; கையுறை, முகக்கவசம் அணியுங்கள்.",
    },
    "weather_day": {
        "en": "{district}, {date}: rain {rain}% ({rain_mm} mm), {tmin} to {tmax} °C, humidity {humidity}%, wind {wind} km/h.",
        "hi": "{district}, {date}: बारिश की संभावना {rain}% ({rain_mm} mm), तापमान {tmin} से {tmax} °C, नमी {humidity}%, हवा {wind} km/h।",
        "hi-en": "{district}, {date}: rain {rain}% ({rain_mm} mm), temperature {tmin} se {tmax} °C, humidity {humidity}%, wind {wind} km/h.",
        "mr": "{district}, {date}: पावसाची शक्यता {rain}% ({rain_mm} mm), तापमान {tmin} ते {tmax} °C, आर्द्रता {humidity}%, वारा {wind} km/h.",
        "te": "{district}, {date}: వర్షం అవకాశం {rain}% ({rain_mm} mm), ఉష్ణోగ్రత {tmin} నుండి {tmax} °C, తేమ {humidity}%, గాలి {wind} km/h.",
        "ta": "{district}, {date}: மழை வாய்ப்பு {rain}% ({rain_mm} mm), வெப்பநிலை {tmin} முதல் {tmax} °C, ஈரப்பதம் {humidity}%, காற்று {wind} km/h.",
    },
    "no_weather": {
        "en": "I have no weather forecast for {district}.",
        "hi": "{district} का मौसम पूर्वानुमान मेरे पास नहीं है।",
        "hi-en": "{district} ka weather forecast mere paas nahi hai.",
        "mr": "{district} चा हवामान अंदाज माझ्याकडे नाही.",
        "te": "{district} వాతావరణ అంచనా నా దగ్గర లేదు.",
        "ta": "{district} க்கான வானிலை முன்னறிவிப்பு என்னிடம் இல்லை.",
    },
    "knowledge_answer": {
        "en": "Here is what {doc} says ({section}): {quote}",
        "hi": "{doc} ({section}) में लिखा है: {quote}",
        "hi-en": "{doc} ({section}) mein likha hai: {quote}",
        "mr": "{doc} ({section}) मध्ये लिहिले आहे: {quote}",
        "te": "{doc} ({section})లో ఇలా ఉంది: {quote}",
        "ta": "{doc} ({section}) இல் உள்ளது: {quote}",
    },
}


def render(key: str, lang: str, **params) -> str:
    """Fill a message template in `lang` (falls back to English if a string is missing).

    {field_officer}, {expert}, {banned} ... are filled with glossed terms automatically
    unless the caller passes them explicitly.
    """
    templates = MESSAGES[key]
    template = templates.get(lang) or templates["en"]
    for t in TERMS:
        params.setdefault(t, term(t, lang))
    return template.format(**params)


# ---------------------------------------------------------------------------
# Crop and pest names (glossary.csv terms where they exist)
# ---------------------------------------------------------------------------

CROP_LABELS: dict[str, dict[str, str]] = {
    "soybean": {"hi": "सोयाबीन", "mr": "सोयाबीन", "te": "సోయాబీన్", "ta": "சோயாபீன்"},
    "onion": {"hi": "प्याज़", "mr": "कांदा", "te": "ఉల్లి", "ta": "வெங்காயம்"},
    "cotton": {"hi": "कपास", "mr": "कापूस", "te": "పత్తి", "ta": "பருத்தி"},
    "paddy": {"hi": "धान", "mr": "भात", "te": "వరి (వడ్లు)", "ta": "நெல்"},
    "wheat": {"hi": "गेहूँ", "mr": "गहू", "te": "గోధుమ", "ta": "கோதுமை", "hi-en": "gehu"},
    "gram": {"hi": "चना", "mr": "हरभरा", "te": "శనగ", "ta": "கொண்டைக்கடலை", "hi-en": "chana"},
    "turmeric": {"hi": "हल्दी", "mr": "हळद", "te": "పసుపు", "ta": "மஞ்சள்", "hi-en": "haldi"},
    "groundnut": {"hi": "मूंगफली", "mr": "भुईमूग", "te": "వేరుశెనగ", "ta": "நிலக்கடலை"},
    "chilli": {"hi": "मिर्च", "mr": "मिरची", "te": "మిరప", "ta": "மிளகாய்", "hi-en": "mirchi"},
}

TARGET_LABELS: dict[str, dict[str, str]] = {
    "rust": {"hi": "गेरुआ रोग (rust)", "hi-en": "gerua (rust)", "mr": "तांबेरा (rust)",
             "te": "తుప్పు తెగులు (rust)", "ta": "துரு நோய் (rust)"},
    "pink bollworm": {"hi": "गुलाबी सुंडी (pink bollworm)", "hi-en": "gulabi sundi (pink bollworm)",
                      "mr": "गुलाबी बोंड अळी (pink bollworm)", "te": "గులాబీ రంగు పురుగు (pink bollworm)",
                      "ta": "இளஞ்சிவப்பு காய்ப்புழு (pink bollworm)"},
    "whitefly": {"hi": "सफ़ेद मक्खी (whitefly)", "hi-en": "safed makkhi (whitefly)",
                 "mr": "पांढरी माशी (whitefly)", "te": "తెల్లదోమ (whitefly)", "ta": "வெள்ளை ஈ (whitefly)"},
    "whitefly (yellow mosaic vector)": {"hi": "सफ़ेद मक्खी (whitefly)", "hi-en": "safed makkhi (whitefly)",
                                        "mr": "पांढरी माशी (whitefly)", "te": "తెల్లదోమ (whitefly)",
                                        "ta": "வெள்ளை ஈ (whitefly)"},
    "brown planthopper": {"hi": "भूरा फुदका (brown planthopper)", "hi-en": "brown planthopper",
                          "mr": "तपकिरी तुडतुडे (brown planthopper)", "te": "దోమపోటు (brown planthopper)",
                          "ta": "புகையான் (brown planthopper)"},
    "blast": {"hi": "झोंका रोग (blast)", "hi-en": "blast", "mr": "करपा (blast)",
              "te": "అగ్గి తెగులు (blast)", "ta": "குலை நோய் (blast)"},
    "girdle beetle": {"hi": "चक्र भृंग (girdle beetle)", "mr": "चक्री भुंगा (girdle beetle)"},
    "stem fly": {"hi": "तना मक्खी (stem fly)", "mr": "खोडमाशी (stem fly)"},
    "thrips": {"hi": "थ्रिप्स (thrips)", "mr": "फुलकिडे (thrips)", "te": "తామర పురుగు (thrips)",
               "ta": "இலைப்பேன் (thrips)"},
    "purple blotch": {"hi": "बैंगनी धब्बा (purple blotch)", "mr": "जांभळा करपा (purple blotch)"},
    "sheath blight": {"hi": "शीथ ब्लाइट (sheath blight)", "ta": "இலையுறை கருகல் (sheath blight)"},
    "yellow mosaic": {"hi": "पीला मोज़ेक (yellow mosaic)", "mr": "पिवळा मोझॅक (yellow mosaic)"},
    "healthy": {"hi": "स्वस्थ", "mr": "निरोगी", "te": "ఆరోగ్యం", "ta": "ஆரோக்கியம்"},
}


def crop_label(crop: str | None, lang: str) -> str:
    if not crop:
        return "-"
    return CROP_LABELS.get(crop, {}).get(lang, crop)


def target_label(target: str | None, lang: str) -> str:
    if not target:
        return "-"
    return TARGET_LABELS.get(target, {}).get(lang, target)
