"""Telugu and Hindi for the pages students and parents see (my fees, paying, receipts, log in).

In a template: {% tr "Pay {amount} to {name}" amount=total name=college %}. The English text is the key; values in braces are
filled in (and escaped). The language comes from ?lang=te / hi / en (remembered for the visit), else the student's own
language, else English. Office and owner pages stay in English.
"""
LANGS = [("en", "English"), ("te", "తెలుగు"), ("hi", "हिंदी")]

T = {
    # my fees
    "My fees": ("నా ఫీజులు", "मेरी फीस"),
    "{reg}, {course}, year {year}": ("{reg}, {course}, {year}వ సంవత్సరం", "{reg}, {course}, वर्ष {year}"),
    "You have to pay": ("మీరు కట్టవలసినది", "आपको भुगतान करना है"),
    "Past last date": ("చివరి తేదీ దాటినవి", "अंतिम तिथि बीत चुकी"),
    "Paid": ("కట్టినది", "भुगतान हो चुका"),
    "Total": ("మొత్తం", "कुल"),
    "Waiting for the college to check": ("కాలేజీ చెక్ చేయాల్సినవి", "कॉलेज की जाँच बाकी"),
    "Sent": ("పంపిన సమయం", "भेजा गया"),
    "UTR": ("UTR", "UTR"),
    "Amount": ("మొత్తం", "राशि"),
    "Receipts": ("రసీదులు", "रसीदें"),
    "Fee statement:": ("ఫీజు స్టేట్‌మెంట్:", "फीस विवरण:"),
    "Tuition fee certificate for income tax (80C):": ("ఇన్‌కమ్ టాక్స్ కోసం ట్యూషన్ ఫీజు సర్టిఫికెట్ (80C):", "आयकर के लिए ट्यूशन फीस प्रमाणपत्र (80C):"),
    "Date": ("తేదీ", "तारीख"),
    "Receipt": ("రసీదు", "रसीद"),
    "Receipts appear here after you pay.": ("మీరు కట్టిన తర్వాత రసీదులు ఇక్కడ కనిపిస్తాయి.", "भुगतान के बाद रसीदें यहाँ दिखेंगी।"),
    "Scholarship pays {amount}": ("స్కాలర్‌షిప్ {amount} కడుతుంది", "छात्रवृत्ति {amount} देगी"),
    # fees to pay
    "Fees to pay": ("కట్టవలసిన ఫీజులు", "देय फीस"),
    "Tick the fees. You can pay part of one now, at least ₹500.": ("ఫీజులను టిక్ చేయండి. ఒక ఫీజులో కొంత భాగం ఇప్పుడు కట్టవచ్చు, కనీసం ₹500.",
                                                                     "फीस चुनें। आप अभी किसी फीस का कुछ हिस्सा भी दे सकते हैं, कम से कम ₹500।"),
    "{amount} pending": ("{amount} బాకీ", "{amount} बाकी"),
    "{amount} being checked": ("{amount} చెక్ అవుతోంది", "{amount} की जाँच हो रही है"),
    "Request sent": ("రిక్వెస్ట్ పంపారు", "अनुरोध भेजा गया"),
    "Request not approved:": ("రిక్వెస్ట్ ఆమోదించలేదు:", "अनुरोध स्वीकार नहीं हुआ:"),
    "Need more time or parts?": ("ఎక్కువ సమయం లేదా భాగాలుగా కావాలా?", "अधिक समय या किस्तें चाहिए?"),
    "Pay by UPI": ("UPI ద్వారా కట్టండి", "UPI से भुगतान करें"),
    "Bank transfer (NEFT/IMPS)": ("బ్యాంక్ ట్రాన్స్‌ఫర్ (NEFT/IMPS)", "बैंक ट्रांसफर (NEFT/IMPS)"),
    "Online payment is not set up yet. Please pay at the college office.": ("ఆన్‌లైన్ పేమెంట్ ఇంకా సెట్ కాలేదు. దయచేసి కాలేజీ ఆఫీసులో కట్టండి.",
                                                                              "ऑनलाइन भुगतान अभी शुरू नहीं हुआ है। कृपया कॉलेज कार्यालय में भुगतान करें।"),
    "Nothing to pay now.": ("ఇప్పుడు కట్టవలసింది ఏమీ లేదు.", "अभी कुछ भी देय नहीं है।"),
    "Late fee {amount}": ("లేట్ ఫీజు {amount}", "विलंब शुल्क {amount}"),
    # UPI
    "Pay {amount} to {name}.": ("{name} కి {amount} కట్టండి.", "{name} को {amount} का भुगतान करें।"),
    "Scan the code with any UPI app, or tap the button on your phone.": ("ఏ UPI యాప్‌తో అయినా కోడ్ స్కాన్ చేయండి, లేదా ఫోన్‌లో బటన్ నొక్కండి.",
                                                                           "किसी भी UPI ऐप से कोड स्कैन करें, या फ़ोन पर बटन दबाएँ।"),
    "Open UPI app on this phone": ("ఈ ఫోన్‌లో UPI యాప్ ఓపెన్ చేయండి", "इस फ़ोन पर UPI ऐप खोलें"),
    "UPI ID": ("UPI ID", "UPI ID"),
    "Note": ("నోట్", "नोट"),
    "Pay exactly {amount} and check that the name in your UPI app is {name}. The money goes straight to the college.":
        ("సరిగ్గా {amount} కట్టండి, మీ UPI యాప్‌లో పేరు {name} అని ఉందో చూడండి. డబ్బులు నేరుగా కాలేజీకి వెళ్తాయి.",
         "ठीक {amount} का भुगतान करें और देखें कि आपके UPI ऐप में नाम {name} है। पैसे सीधे कॉलेज को जाते हैं।"),
    "Type the UTR from your UPI app after paying.": ("కట్టిన తర్వాత మీ UPI యాప్‌లోని UTR టైప్ చేయండి.", "भुगतान के बाद अपने UPI ऐप से UTR लिखें।"),
    "It has 12 digits. It may be called UPI reference number or UPI Ref No.": ("అందులో 12 అంకెలు ఉంటాయి. దాన్ని UPI reference number లేదా UPI Ref No. అని కూడా అంటారు.",
                                                                                 "इसमें 12 अंक होते हैं। इसे UPI reference number या UPI Ref No. भी कहते हैं।"),
    "UTR (12 digits)": ("UTR (12 అంకెలు)", "UTR (12 अंक)"),
    "I have paid, send for checking": ("నేను కట్టాను, చెక్ కోసం పంపండి", "मैंने भुगतान कर दिया, जाँच के लिए भेजें"),
    "Cancel": ("రద్దు చేయండి", "रद्द करें"),
    # bank transfer
    "Pay by bank transfer": ("బ్యాంక్ ట్రాన్స్‌ఫర్ ద్వారా కట్టండి", "बैंक ट्रांसफर से भुगतान करें"),
    "Send {amount} from your netbanking or bank app by NEFT or IMPS to this account:": (
        "మీ నెట్‌బ్యాంకింగ్ లేదా బ్యాంక్ యాప్ నుండి NEFT లేదా IMPS ద్వారా ఈ అకౌంట్‌కి {amount} పంపండి:",
        "अपनी नेटबैंकिंग या बैंक ऐप से NEFT या IMPS द्वारा इस खाते में {amount} भेजें:"),
    "Account name": ("అకౌంట్ పేరు", "खाते का नाम"),
    "Account number": ("అకౌంట్ నంబర్", "खाता संख्या"),
    "IFSC": ("IFSC", "IFSC"),
    "Bank": ("బ్యాంక్", "बैंक"),
    "Remarks": ("రిమార్క్స్", "टिप्पणी"),
    "Send exactly {amount}. Check that your bank shows the name {name} before you confirm. The money goes straight to the college. NEFT can take up to a few hours; IMPS is usually instant.":
        ("సరిగ్గా {amount} పంపండి. కన్ఫర్మ్ చేసే ముందు మీ బ్యాంక్‌లో పేరు {name} అని ఉందో చూడండి. డబ్బులు నేరుగా కాలేజీకి వెళ్తాయి. NEFT కి కొన్ని గంటలు పట్టవచ్చు; IMPS సాధారణంగా వెంటనే అవుతుంది.",
         "ठीक {amount} भेजें। पुष्टि करने से पहले देखें कि बैंक में नाम {name} दिख रहा है। पैसे सीधे कॉलेज को जाते हैं। NEFT में कुछ घंटे लग सकते हैं; IMPS आमतौर पर तुरंत होता है।"),
    "Type the UTR or reference number your bank shows after the transfer.": ("ట్రాన్స్‌ఫర్ తర్వాత మీ బ్యాంక్ చూపించే UTR లేదా రిఫరెన్స్ నంబర్ టైప్ చేయండి.",
                                                                               "ट्रांसफर के बाद बैंक जो UTR या रेफ़रेंस नंबर दिखाए, वह लिखें।"),
    "IMPS: usually 12 digits. NEFT: often 16 letters and numbers, like HDFCN52026123456.": (
        "IMPS: సాధారణంగా 12 అంకెలు. NEFT: తరచుగా 16 అక్షరాలు, అంకెలు, ఉదా: HDFCN52026123456.",
        "IMPS: आमतौर पर 12 अंक। NEFT: अक्सर 16 अक्षर और अंक, जैसे HDFCN52026123456।"),
    "UTR / reference number": ("UTR / రిఫరెన్స్ నంబర్", "UTR / रेफ़रेंस नंबर"),
    "I have sent it, send for checking": ("నేను పంపాను, చెక్ కోసం పంపండి", "मैंने भेज दिया, जाँच के लिए भेजें"),
    # after paying
    "Payment": ("పేమెంట్", "भुगतान"),
    "Waiting for the college": ("కాలేజీ చెక్ కోసం వేచి ఉంది", "कॉलेज की जाँच बाकी है"),
    "The college will check UTR {utr} in its bank and then give the receipt. Do not pay again for these fees.": (
        "కాలేజీ తమ బ్యాంక్‌లో UTR {utr} చెక్ చేసి రసీదు ఇస్తుంది. ఈ ఫీజులకు మళ్ళీ కట్టకండి.",
        "कॉलेज अपने बैंक में UTR {utr} जाँच कर रसीद देगा। इन फीस के लिए दोबारा भुगतान न करें।"),
    "Not accepted": ("అంగీకరించలేదు", "स्वीकार नहीं हुआ"),
    "This payment was not completed.": ("ఈ పేమెంట్ పూర్తి కాలేదు.", "यह भुगतान पूरा नहीं हुआ।"),
    "If money was taken from your account, contact the college office with the UTR from your UPI or bank app.": (
        "మీ అకౌంట్ నుండి డబ్బులు కట్ అయితే, మీ UPI లేదా బ్యాంక్ యాప్‌లోని UTR తో కాలేజీ ఆఫీసును సంప్రదించండి.",
        "अगर आपके खाते से पैसे कट गए हैं, तो UPI या बैंक ऐप के UTR के साथ कॉलेज कार्यालय से संपर्क करें।"),
    "Back to my fees": ("నా ఫీజులకు వెనక్కి", "मेरी फीस पर वापस"),
    # log in
    "Fee portal": ("ఫీజు పోర్టల్", "फीस पोर्टल"),
    "Registration number or login ID": ("రిజిస్ట్రేషన్ నంబర్ లేదా లాగిన్ ID", "रजिस्ट्रेशन नंबर या लॉगिन ID"),
    "Password": ("పాస్‌వర్డ్", "पासवर्ड"),
    "Log in": ("లాగిన్", "लॉगिन"),
    "Log out": ("లాగౌట్", "लॉगआउट"),
    "Forgot password?": ("పాస్‌వర్డ్ మర్చిపోయారా?", "पासवर्ड भूल गए?"),
    "First time? Ask the college office for a temporary password.": ("మొదటిసారా? తాత్కాలిక పాస్‌వర్డ్ కోసం కాలేజీ ఆఫీసును అడగండి.",
                                                                      "पहली बार? अस्थायी पासवर्ड के लिए कॉलेज कार्यालय से पूछें।"),
}


def lang_of(request, context=None):
    """en, te or hi for this page."""
    if request is not None:
        asked = request.GET.get("lang", "")
        if asked in ("en", "te", "hi"):
            if hasattr(request, "session"):
                request.session["lang"] = asked
            return asked
        if hasattr(request, "session") and request.session.get("lang") in ("en", "te", "hi"):
            return request.session["lang"]
    s = (context or {}).get("s") or getattr(request, "student", None)
    lang = getattr(s, "language", "") if s is not None else ""
    return lang if lang in ("te", "hi") else "en"


def translate(text, lang):
    if lang == "en" or text not in T:
        return text
    return T[text][0 if lang == "te" else 1]
