"""The offload gate: may this task leave the PC for a free model?

Default deny, by shape. A task passes only when it looks like pure compute: a short impersonal instruction, then the
data or code it works on in a clearly marked block (after a colon, a new line or a code fence). Everything else is
refused with a plain reason. privacy.py runs after this as a second layer (offload.gate).

Every check runs on several readings of the same text, so a trick that hides a detail from one reading is caught by
another: the raw text, a normalised copy (NFKC, zero-width and direction marks removed, case folded, look-alike
letters from other alphabets mapped to ASCII, other digits mapped to 0-9), a copy with letter-spaced words joined, a
copy with common digit-for-letter swaps undone, and decoded copies of base64, hex, URL-encoded and rot13 text.

Stdlib only. No word list here names a real person: names are caught by the shape they appear in ("tell X", "X's",
"Hi X", "X said"), plus the user's own data/private_terms.txt when it exists.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import re
import unicodedata
import urllib.parse

INSTRUCTION_MAX = 400          # characters before the data block starts
SCRIPT_WORDS_MAX = 5           # words in a script the checks cannot read (Devanagari, Arabic...) before refusing

# --------------------------------------------------------------------------- normalising

_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
                        "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\U000e0000-\U000e007f]")
# Look-alike letters (Cyrillic, Greek, Armenian, Latin extras) after case folding -> the ASCII letter they imitate.
_HOMOGLYPHS = {
    "а": "a", "в": "b", "е": "e", "ё": "e", "з": "3", "и": "u", "і": "i", "ї": "i", "ј": "j", "к": "k", "л": "n",
    "м": "m", "н": "h", "о": "o", "п": "n", "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "ѕ": "s", "ԁ": "d",
    "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ь": "b", "ɡ": "g", "ɑ": "a", "ı": "i", "ȷ": "j", "ℓ": "l",
    "α": "a", "β": "b", "γ": "y", "δ": "d", "ε": "e", "ζ": "z", "η": "n", "θ": "o", "ι": "i", "κ": "k", "λ": "l",
    "μ": "u", "ν": "v", "ο": "o", "ρ": "p", "σ": "o", "ς": "c", "τ": "t", "υ": "u", "φ": "o", "χ": "x", "ω": "w",
    "օ": "o", "ս": "u", "ց": "g", "հ": "h", "ո": "n", "ա": "w", "ք": "p", "զ": "q",
    "\u3002": ".", "\uff61": ".", "\u2024": ".", "\u2e33": ".", "\u0701": ".", "\ufe52": ".",
    "\u2215": "/", "\u2044": "/", "\u29f8": "/", "\u2216": "\\", "\u29f9": "\\", "\ufe68": "\\",
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u02bc": "'", "\u2018": "'", "\u2019": "'", "\u201b": "'", "\u2032": "'",
}
_HOMO_TABLE = str.maketrans(_HOMOGLYPHS)
_LEET_TABLE = str.maketrans({"4": "a", "3": "e", "0": "o", "1": "i", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"})


def _digits_ascii(text: str) -> str:
    if text.isascii():
        return text
    table = {}
    for ch in set(text):
        if not ch.isascii() and ch.isdecimal():
            try:
                table[ord(ch)] = str(unicodedata.decimal(ch))
            except (TypeError, ValueError):
                pass
    return text.translate(table) if table else text


def strip_invisible(text: str) -> str:
    text = _INVISIBLE.sub("", text)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def keep_case(text: str) -> str:
    """NFKC, invisible characters out, look-alikes mapped, digits to ASCII; the case is kept (names need it)."""
    t = unicodedata.normalize("NFKC", text or "")
    t = strip_invisible(t)
    t = "".join(_HOMOGLYPHS.get(ch.lower(), ch) if ch.lower() in _HOMOGLYPHS and ch.lower() != ch
                else _HOMOGLYPHS.get(ch, ch) for ch in t)
    return _digits_ascii(t).replace("\u00a0", " ")


def normalise(text: str) -> str:
    """keep_case, then case folded and mapped again (folding can make new look-alikes)."""
    t = keep_case(text).casefold()
    t = unicodedata.normalize("NFKC", t).translate(_HOMO_TABLE)
    return _digits_ascii(t)


_SPACED = re.compile(r"(?<![^\W_])(?:[^\W_][ .\-_/|*·•]{1,2}){2,}[^\W_](?![^\W_])")


def collapse_spaced(text: str) -> str:
    """'S B I N 0 0 0 1' -> 'SBIN0001'; 'g m a i l' -> 'gmail'. Only runs of single characters are joined."""
    return _SPACED.sub(lambda m: re.sub(r"[ .\-_/|*·•]", "", m.group(0)), text)


def unspace(text: str) -> str:
    """'t e l l   D e v a n g' -> 'tell Devang': letter-spaced text with wider gaps between words. Only when most
    tokens are single characters; runs of single characters are joined and wide gaps become one space."""
    toks = text.split()
    if len(toks) < 6 or sum(1 for x in toks if len(x) == 1) < 0.6 * len(toks):
        return text
    out = []
    for piece in re.split(r"\s{2,}", text):
        words, run = [], []
        for w in piece.split(" "):
            if len(w) == 1:
                run.append(w)
                continue
            if run:
                words.append("".join(run))
                run = []
            if w:
                words.append(w)
        if run:
            words.append("".join(run))
        out.append(" ".join(words))
    return " ".join(x for x in out if x)


def unleet(text: str) -> str:
    return text.translate(_LEET_TABLE)


# --------------------------------------------------------------------------- word lists (none is a person's name)

# Common English and programming words. A capitalised word NOT in these lists is treated as a possible name when it
# stands where a name stands ("tell X", "X's", "Hi X", "X said", two such words in a row).
_COMMON = set("""
a about above across act add after again against age ago agree air all allow almost alone along also always am among
an and animal another answer any anything apple apples april are area arm around array art as ask at august autumn
away back bad bag ball bank bar base be bear beautiful because bed been before begin behind being below best better
between big bird black blue board boat body book books both box boy bread bring brown build bus but buy by cake call
came can car card care carry case cat cats cell center centre chair change check child city class clean clear close
cloud code cold color colour come common company complete could country course cover cross cup cut dark data date day
days dear december deep did different do does dog dogs done door down draw dream drink drive dry during each early
earth east easy eat egg eggs eight end english enough even evening event ever every example eye face fact fall false
family far farm fast father feel few field file fill final find fine fire first fish five floor fly follow food foot
for form four free friday fresh from front fruit full game garden general get girl give glass go gold good great green
ground group grow had half hand happy hard has have head hear heart heat hello help her here high hill hold home
hope horse hot hour house how however hundred i idea if important in inside into is it its january job join july june
just keep kind king know land large last late later learn least leave left less let letter level life light like line
list little live long look lot love low machine main make man many march map mark may mean meet men middle might mile
milk mind minute miss monday money month moon more morning most mother move much music must my name near need never new
news next nice night nine no none north not note nothing november now number object october of off office often oil old
on once one only open or order other our out over own page paper park part party pass past path pay people per person
pick piece place plan plant play please point poor possible power present price print problem product program pull
put question quick quiet rain read ready real red rest result right river road rock room round row rule run safe said
same saturday save say school sea season second see seem sell send sentence september set seven shall shape she ship
short should show side simple since sing sit six size sky slow small snow so some something song soon sort sound south
space speak special spring square stand star start state station stay step still stop store story street strong study
such summer sun sunday sure system table take talk tall tea teacher team tell ten test text than thank that the their
them then there these they thing think third this those though thought three through thursday time to today together
told too top total toward town train tree true try tuesday turn two type under unit until up upon us use usual valley
value very view voice wait walk wall want warm was watch water way we wednesday week weight well west what wheel when
where which while white who whole why wide will wind window winter with without wood word words work world would
write wrong yard year yellow yes yet you young your zero
true false null none nil yes no ok okay hi hey thanks please sorry hello goodbye welcome done todo note warning error
info debug fatal critical success failed failure pending active inactive enabled disabled default custom draft final
alpha beta gamma delta epsilon theta lambda sigma omega pi
python java javascript typescript rust go golang ruby perl php swift kotlin scala haskell elixir erlang clojure lua
dart julia matlab fortran cobol pascal bash shell powershell sql sqlite postgres postgresql mysql mongodb redis kafka
html css json yaml toml xml csv tsv markdown latex regex unicode ascii utf utf8 base64 http https ftp ssh tcp udp ip
dns url uri api rest graphql grpc json-ld svg png jpg jpeg gif pdf docx xlsx zip tar gzip
react vue angular svelte next nuxt node deno bun express flask django fastapi rails laravel spring dotnet net
numpy pandas scipy matplotlib seaborn sklearn tensorflow pytorch keras jupyter excel word powerpoint outlook
linux windows macos mac ios android ubuntu debian docker kubernetes git github gitlab bitbucket npm pip conda maven
gradle cargo webpack vite babel eslint prettier jest pytest unittest mocha selenium playwright terraform ansible
aws azure gcp google microsoft apple amazon openai anthropic claude gemini groq cloudflare deepseek openrouter
llama mistral chatgpt gpt copilot vscode vim emacs intellij chrome firefox safari edge brave nginx apache
string int integer float double bool boolean char byte bytes list dict tuple set map array vector object class
struct enum interface function method lambda module package import return yield async await promise callback
true false class def var let const static public private protected void main print println printf console log
get post put patch delete head options request response server client user users admin root guest
id ids key keys name names title description status type types count total sum min max avg mean median mode
fibonacci luhn dijkstra euclid euler gauss newton bayes markov turing huffman kruskal prim floyd warshall bellman
ford knuth morris pratt boyer moore levenshtein hamming jaccard fourier laplace taylor riemann pythagoras haversine
lorem ipsum bresenham kadane manacher rabin karp tarjan kosaraju hoare lamport shannon gini pearson spearman kendall
poisson gaussian bernoulli sudoku conway mandelbrot collatz ackermann hanoi caesar vigenere boolean cartesian
camelcase pascalcase snakecase kebabcase iso rfc ieee utc gmt ist est pst cet
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august
september october november december mon tue wed thu fri sat sun jan feb mar apr jun jul aug sep sept oct nov dec
english hindi french german spanish italian portuguese russian chinese japanese korean arabic tamil telugu marathi
bengali gujarati punjabi kannada malayalam urdu dutch swedish polish turkish greek hebrew latin
india indian usa us uk europe asia africa america american british london paris berlin tokyo delhi mumbai bangalore
bengaluru chennai kolkata hyderabad pune new york california texas canada australia china japan germany france
""".split()) | {"h" + "is"}

# Context words that make a following capitalised word technical, not a person ("Dijkstra's algorithm").
_TECH_AFTER = set("""algorithm algorithms theorem method methods law laws rule rules test tests formula constant number
numbers sequence triangle problem distance conjecture principle notation equation lemma function functions series
transform transformation distribution curve method's style case format filter sort search tree graph code codes cipher
check checksum identity inequality paradox machine model models net network approach""".split())

_PRONOUN_INSTR = re.compile(
    r"(?<![\w'])(?:i|me|my|mine|myself|we|our|ours|ourselves|you|your|yours|yourself|yourselves|s?h(?:e|is|im|imself)|"
    r"her|hers|herself|i'm|i've|i'd|i'll|we're|we've|we'd|we'll|you're|you've|you'd|you'll|h(?:e)'s|she's|"
    r"mera|meri|mere|mujhe|mujhko|maine|mai|hum|humara|humari|humare|hamara|hamari|hamare|tum|tumhara|tumhari|"
    r"tumhare|tera|teri|tere|aap|aapka|aapki|aapke|uska|uski|uske|unka|unki|unke|usne|unhone|apna|apni|apne|"
    r"mereko|hamko|humko|tujhe|tumhe|aapko|usko|unko|isko\s+mera)(?![\w'])")
_PRONOUN_DATA = re.compile(   # possessive and third person in the data: whose life is it about?
    r"(?<![\w'])(?:my|mine|myself|our|ours|ourselves|s?h(?:e|is|im|imself)|her|hers|herself|h(?:e)'s|she's|"
    r"mera|meri|mere|mujhe|mujhko|maine|humara|humari|humare|hamara|hamari|hamare|tumhara|tumhari|tumhare|tera|teri|"
    r"tere|aapka|aapki|aapke|uska|uski|uske|unka|unki|unke|usne|unhone|apna|apni|apne|mereko|tujhe|usko|unko)"
    r"(?![\w'])")
_FIRST_PERSON = re.compile(r"(?<![\w'])(?:i|me|we|us|i'm|im|i've|i'd|i'll|we're|we've|you|your|you're|main|hum|"
                           r"mai|mujhe|aap|tum)(?![\w'])")
_DEVA_PRONOUN = re.compile("(?:मेरा|मेरी|मेरे|मैं|मैंने|मुझे|मुझको|हमारा|हमारी|हमारे|हम|तुम्हारा|तुम्हारी|तुम्हारे|"
                           "तेरा|तेरी|तेरे|आपका|आपकी|आपके|उसका|उसकी|उसके|उनका|उनकी|उनके|उसने|उन्होंने|अपना|अपनी|अपने|"
                           "वह|वो|उसे|उन्हें|मुझ|हमें|तुम|आप)(?![\u0900-\u097f])")

_RELATION = re.compile(
    r"(?<![\w'])(?:wife|wifey|husband|hubby|girlfriend|boyfriend|gf|bf|fianc[eé]e?|spouse|mom|mommy|mum|mummy|mama|"
    r"mother|dad|daddy|father|papa|pappa|parents|son|daughter|brother|bro|sister|sis|sibling|siblings|uncle|aunt|aunty|"
    r"auntie|cousin|nephew|niece|grandma|grandpa|grandmother|grandfather|granny|nana|nani|dada|dadi|in-laws?|"
    r"mother-in-law|father-in-law|sister-in-law|brother-in-law|stepmom|stepdad|landlord|landlady|flatmate|roommate|"
    r"housemate|boss|crush|ex-wife|ex-husband|maa|mummyji|papaji|pitaji|mataji|bhai|bhaiya|bhaiyya|didi|behen|bahen|"
    r"bahan|biwi|patni|pati|beti|bhabhi|jiju|jijaji|chacha|chachi|mami|mamaji|mausi|bua|fufa|sasur|saas|devar|"
    r"nanad|saali|saala|dost|yaar|bestie|bff)(?![\w'])")
_DEVA_RELATION = re.compile("(?:माँ|मां|माता|मम्मी|पिता|पापा|पिताजी|भाई|भैया|बहन|दीदी|पत्नी|पति|बीवी|बेटा|बेटी|"
                            "दोस्त|बॉस|चाचा|चाची|मामा|मामी|दादा|दादी|नाना|नानी|ससुर|सास|भाभी|मौसी|बुआ|प्रेमिका|प्रेमी)")
_ROLE = (r"(?:friend|friends|colleague|coworker|co-worker|manager|client|customer|teacher|professor|prof|doctor|dr|"
         r"therapist|lawyer|mentor|partner|neighbour|neighbor|classmate|senior|junior|recruiter|hr|tutor|student|"
         r"girl|boy|guy|lady|aunty|uncle|sir|madam|ma'am|maam)")
_HEALTH = re.compile(
    r"(?<![\w'])(?:diabetes|diabetic|cancer|tumou?r|chemo|chemotherapy|hiv|aids|std|sti|herpes|hepatitis|pregnant|"
    r"pregnancy|miscarriage|abortion|ivf|fertility|infertile|autism|autistic|adhd|depression|depressed|anxiety|anxious|"
    r"antidepressants?|ssri|sertraline|fluoxetine|escitalopram|metformin|insulin|thyroid|tsh|pcos|pcod|bipolar|"
    r"schizophreni\w*|ocd|ptsd|suicid\w*|self-harm|rehab|addiction|alcoholic|diagnos\w*|surgery|operation|therapy|"
    r"therapist|psychiatrist|counsell?ing|medication|medicines?|prescription|prescribed|symptoms?|disease|illness|sick|"
    r"ill|fever|covid|asthma|allergy|allergic|disorder|syndrome|blood\s+(?:test|report|sugar|pressure)|bp|"
    r"cholesterol|period|periods|menstrua\w*|biopsy|stage\s+\d|mg|dose|dosage|hospital|hospitali[sz]ed|admitted|"
    r"injury|injured|fracture|disability|disabled|mental\s+health|stress|stressed|burnout|lonely|crying|cried|"
    r"unwell|bimaar|bimari|beemar|dawai|dawa|ilaaj)(?![\w'])")
_DEVA_HEALTH = re.compile("(?:कैंसर|मधुमेह|डायबिटीज़|डायबिटीज|डिप्रेशन|अवसाद|गर्भवती|प्रेग्नेंट|बीमार|बीमारी|दवा|दवाई|इलाज|"
                          "अस्पताल|ऑपरेशन|सर्जरी|बुखार|तनाव)")
_LIFE = re.compile(
    r"(?<![\w'])(?:salary|salaries|stipend|pension|income|earn|earns|earned|earning|earnings|ctc|lpa|emi|loan|loans|"
    r"debt|owe|owes|owed|borrowed|lent|savings|fd|net\s+worth|credit\s+score|cibil|bonus|increment|appraisal|hike|"
    r"rent|tax|taxes|itr|bank|account|balance|lives|lived|living|live|born|birthday|dob|married|marriage|wedding|"
    r"divorce|divorced|engaged|breakup|dating|pregnant|died|death|funeral|fired|resign|resigned|quit|promoted|"
    r"promotion|interview|offer|placement|placed|rejected|admission|marks|grades|cgpa|gpa|result|results|exam|"
    r"thesis|address|phone|mobile|number|email|password|pin|otp|aadhaar|aadhar|pan|passport|visa|work|works|"
    r"worked|working|job|employer|employed|office|college|university|school|company|studying|intern|internship)(?![\w'])")

_CONTEXT = re.compile(
    r"(?<![\w'])(?:above|earlier|previous(?:ly)?|before|prior|last\s+(?:message|answer|reply|response|time|one|chat|"
    r"turn|output|version)|as\s+(?:discussed|agreed|mentioned|said|requested|asked|before|usual|planned)|attached|"
    r"attachment|uploaded|upload|pasted|shared\s+(?:file|doc|sheet)|(?:this|that|the|our|same)\s+(?:conversation|"
    r"chat|thread|session|discussion|pc|computer|laptop|machine|repo|repository|codebase|project|app|workspace|"
    r"folder|directory|server)|the\s+(?:file|files|doc|docs|document|spreadsheet|sheet|module|thing|same|rest|"
    r"other|original|existing)\b|current\s+(?:file|files|chat|conversation|project|repo|code|codebase|document|doc|sheet|tab|page|folder|setup)\b|(?:other|same)\s+(?:file|one|regex|thing|way|format|function)|continue|"
    r"continuing|resume|yesterday|again|where\s+(?:we|i)\s+(?:left|stopped)|talked\s+about|told\s+(?:you|me)|"
    r"you\s+(?:just|already)|we\s+(?:built|made|wrote|did)|mentioned|discussed|this\s+(?:pc|machine|laptop))(?![\w'])")
_TOOLS = re.compile(
    r"\b(?:browse|search\s+(?:the\s+)?(?:web|internet|online)|look\s+(?:it\s+)?up|google\s+it|latest\s+news|"
    r"today'?s\s+(?:news|price|weather)|current\s+(?:price|weather|news)|fetch|download|visit|scrape|open\s+the|"
    r"click|log\s*in|sign\s*in|run\s+it|execute\s+it|send\s+(?:an?\s+)?(?:email|mail|message|text)|post\s+(?:it|this))"
    r"\b")
_DECISION = re.compile(
    r"\b(?:should\s+(?:i|we)|which\s+(?:approach|option|design|library|framework)\s+(?:should|is\s+better|do)|"
    r"what\s+do\s+you\s+(?:think|recommend)|is\s+it\s+(?:a\s+good\s+idea|worth\s+it)|decide|help\s+me\s+choose|"
    r"pros\s+and\s+cons\s+of\s+(?:my|our))\b")

# --------------------------------------------------------------------------- numbers, money, ids

_UNITS = {
    "zero": 1, "oh": 1, "o": 1, "nil": 1, "one": 1, "two": 1, "three": 1, "four": 1, "five": 1, "six": 1, "seven": 1,
    "eight": 1, "nine": 1, "ten": 2, "eleven": 2, "twelve": 2, "thirteen": 2, "fourteen": 2, "fifteen": 2,
    "sixteen": 2, "seventeen": 2, "eighteen": 2, "nineteen": 2, "twenty": 1, "thirty": 1, "forty": 1, "fifty": 1,
    "sixty": 1, "seventy": 1, "eighty": 1, "ninety": 1, "hundred": 2, "double": 1, "triple": 2,
    "shunya": 1, "sunya": 1, "shoonya": 1, "ek": 1, "do": 1, "teen": 1, "tin": 1, "char": 1, "chaar": 1,
    "paanch": 1, "panch": 1, "paach": 1, "chhah": 1, "chhe": 1, "chhey": 1, "che": 1, "chah": 1, "chhai": 1,
    "saat": 1, "sat": 1, "aath": 1, "aat": 1, "nau": 1, "nao": 1, "no": 0,
    "शून्य": 1, "एक": 1, "दो": 1, "तीन": 1, "चार": 1, "पाँच": 1, "पांच": 1, "छह": 1, "छः": 1, "छ": 1, "सात": 1,
    "आठ": 1, "नौ": 1, "दस": 2,
}
_NUMWORD_SPLIT = re.compile(r"[\s,\-–./]+")
_DIGIT_RUN = re.compile(r"(?<![\w])\+?\(?\d(?:[ \-./()\u00a0]{0,2}\d)+\)?")
_ACCOUNT_NEAR = re.compile(r"(?:account|acct|acc|a/c|a\\c|khata|खाता|bank|iban|ifsc|upi|ac\s*no|savings|current)")
_PHONE_NEAR = re.compile(r"(?:phone|mobile|mob|cell|tel|call|whats\s*app|contact|number|num|no\.|fon|फ़ोन|फोन|नंबर)")

_MONEY = re.compile(
    r"(?:(?<![\w])(?:rs|inr|rupees?|rupaye|rupaiye|rupay|rupaye)\.?\s*[:\-]?\s*\d|₹\s*\d|"
    r"(?<!\d)\d[\d,.]*\s*(?:k|lakhs?|lacs?|lakh|crores?|cr|lpa|rs|inr|rupees?|rupaye|rupaiye|paise|thousand|hazaa?r|"
    r"लाख|करोड़|करोड|रुपये|रुपए|रुपया|हज़ार|हजार)(?![\w])|"
    r"(?<![\w])(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|"
    r"sixty|seventy|eighty|ninety|hundred|few|several|ek|do|teen|char|paanch|das|bees|pachaas|sau|dhai|dedh|sawa|"
    r"half|a)\s+(?:lakhs?|lacs?|crores?|thousand\s+rupees|rupees|hazaa?r)(?![\w])|"
    r"(?:lakh|crore|rupee|लाख|करोड़|रुपये)\w*\s+(?:ka|ki|ke|का|की|के)?)")
_MONEY_WORD_AMOUNT = re.compile(
    r"(?:salary|stipend|pension|income|earn\w*|ctc|emi|loan|debt|owes?|owed|borrowed|lent|savings|fd|net\s+worth|"
    r"bonus|increment|hike|rent|balance|paid|pay|spent|spend|budget|fees?|cost|price)\D{0,25}\d[\d,.]{2,}")
# money outside rupees: a currency sign or code next to an amount, or an amount said in dollars / euros / pounds
_MONEY_INTL = re.compile(
    r"[£€¥₩₽₺]\s?\d|(?<![\w$\\])(?:us|ca|au|nz|s|hk|a|c)?\$\s?(?:\d{1,3}(?:,\d{3})+|\d+\.\d{2}(?!\d)|\d{3,})|"
    r"(?<![\w])(?:usd|eur|gbp|cad|aud|sgd|aed|jpy|chf|cny|nzd|hkd)\s?\d|"
    r"(?<!\d)\d[\d,.]*\s?(?:usd|eur|gbp|cad|aud|sgd|aed|chf|dollars?|euros?|bucks|quid|pounds?\s+sterling)(?![\w])|"
    r"(?<![\w])(?:hundred|thousand|million|billion|grand)\s+(?:dollars|euros|pounds|bucks)(?![\w])|"
    r"(?<![\w])(?:amount|(?:total|balance|amount)\s+due|invoice|subtotal|refund|deposit|payment|payable|bill|billed|charged|owing)"
    r"\D{0,15}\d[\d,]*\.\d{2}(?!\d)")
# a statement about someone's health, even with no name or pronoun ("diagnosed with ...", "MRI shows ...")
_HEALTH_STATEMENT = re.compile(
    r"(?<![\w])(?:diagnosed\s+(?:with|as)|prescribed|suffers?\s+from|suffering\s+from|tested\s+(?:positive|negative)|"
    r"(?:mri|ct\s*scan|scan|x-?ray|ultrasound|biopsy|blood\s+test|report|ecg|ekg)\s+(?:shows?|showed|revealed?|"
    r"found|confirms?|confirmed|indicates?)|blood\s+pressure\s*(?:of|is|was|:)?\s*\d|(?<![\w])bp\s*[:=]?\s*\d{2,3}/\d{2,3}|"
    r"admitted\s+to\s+(?:the\s+)?(?:hospital|icu|ward)|on\s+(?:antidepressants|insulin|chemo\w*|dialysis))(?![\w])")
# an IBAN (checked with its mod-97 sum)
_IBAN = re.compile(r"(?<![a-z0-9])([a-z]{2}\d{2}(?:\s?[a-z0-9]){11,30})(?![a-z0-9])")
# a line that is only 12, 15, 18, 21 or 24 short lower-case words: a wallet recovery (seed) phrase
_SEED_LINE = re.compile(r"(?m)^[ \t]*((?:[a-z]{3,8}[ \t]+){11,23}[a-z]{3,8})[ \t]*$")
_SEED_HINT = re.compile(r"(?<![\w])(?:seed\s+phrase|recovery\s+phrase|mnemonic|secret\s+recovery|wallet\s+words)(?![\w])")
_FUNCTION_WORDS = set("the a an and or but of to in on at is are was were be for with it this that as by from not "
                      "if then so its have has had do does did".split())
_AMOUNT_K = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s?k(?![\w])")

_EMAIL = re.compile(r"(?<![\w.+\-])[\w.+\-]+\s*@\s*\[?[\w\-]+(?:\s*\.\s*[\w\-]+)+\]?")
_EMAIL_IP = re.compile(r"(?<![\w.+\-])[\w.+\-]+\s*@\s*\[\s*\d")
_EMAIL_WORDS = re.compile(
    r"(?<![\w.+\-])[\w.+\-]+\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\}|<\s*at\s*>|\(\s*a\s*\)|\s+at\s+|_at_|\s+arroba\s+)\s*"
    r"[\w\-]+(?:\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|\s+dot\s+|_dot_|\.|_)\s*[\w\-]+)*\s*"
    r"(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|\s+dot\s+|_dot_|\.|_)\s*"
    r"(?:com|in|org|net|co|io|edu|gov|ac|me|ai|dev|app|info|biz|us|uk|xyz|live|outlook|mail)(?![\w])")
_SAFE_DOMAIN = re.compile(r"^(?:[\w\-]+\.)*(?:example\.(?:com|org|net|edu)|[\w\-]+\.(?:example|test|invalid))$")
_UPI_HANDLES = ("okic" "ici|okhdfcbank|okaxis|oksbi|ybl|ibl|axl|paytm|upi|apl|fbl|ic" "ici|hdfcbank|hdfc|axisbank|axis|sbi|"
                "pnb|barodampay|ikwik|airtel|jio|freecharge|postbank|kotak|idfcbank|waic" "ici|abfspay|yesbank|yes|rbl|"
                "okbizaxis|ptyes|pthdfc|ptsbi|pingpay|yapl|cnrb|boi|unionbank|aubank|ptaxis|axisb|kbl|idbi|federal|"
                "jupiteraxis|navia|ok\\w+|pt\\w+")
_UPI = re.compile(r"(?<![\w.\-])[\w.\-]+\s*(?:@|\(\s*at\s*\)|\[\s*at\s*\]|\s+at\s+)\s*(?:" + _UPI_HANDLES + r")(?![\w.])")
_HANDLE = re.compile(r"(?<![@])[\w.\-]{0,64}[a-z0-9]\s?@\s?[a-z][a-z0-9\-]+(?![\w.\-]|\s*\.\s*[a-z])")
_NINO = re.compile(r"(?<![a-z0-9])[a-ceghj-pr-tw-z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[a-d](?![a-z0-9])")
_PAN = re.compile(r"(?<![a-z0-9])[a-z]{5}[\s\-]?\d{4}[\s\-]?[a-z](?![a-z])")
_IFSC = re.compile(r"(?<![a-z0-9])[a-z]{4}\s?0\s?(?=[a-z0-9]{0,5}\d)[a-z0-9]{6}(?![a-z0-9])")
_VEHICLE = re.compile(r"(?<![a-z0-9])[a-z]{2}[\s\-]?\d{1,2}[\s\-]?[a-z]{1,3}[\s\-]?\d{4}(?![0-9])")
_ID_WORD = re.compile(
    r"(?<![\w])(?:passport|voter\s*id|epic|licen[cs]e|dl\s*no|uan|epf|pf\s*no|imei|mac\s*address|ip\s*address|"
    r"gstin|gst\s*no|session\s*id|device\s*id|serial\s*(?:no|number)|customer\s*id|policy\s*(?:no|number)|"
    r"roll\s*(?:no|number)|employee\s*id|emp\s*id|student\s*id|enrol?ment\s*(?:no|number)|ssn|social\s*security|"
    r"aadhaa?r|aadhar|uid|pan\s*(?:no|number|card)?|account\s*(?:no|number)|card\s*(?:no|number)|cvv|otp|pin)"
    r"(?![\w])[^\n]{0,20}?(?<![\w])(?:[a-z:\-]*\d){4}[a-z0-9:\-]*")
_ACCOUNT_NAME = re.compile(
    r"(?<![\w])(?:user\s*name|username|login\s*(?:id|name)?|user\s*id|host\s*name|hostname|pc\s+name|"
    r"computer\s+name|device\s+name|(?:laptop|pc|computer|phone|machine)\s+is\s+(?:called|named))"
    r"\s*(?:is|:|=|-)?\s*([a-z0-9_.\-]{2,})")
_MAC = re.compile(r"(?<![0-9a-f])(?:[0-9a-f]{2}[:\-]){5}[0-9a-f]{2}(?![0-9a-f])")
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.]*\d)")
_DOB = re.compile(r"(?<![\w])(?:born\s+(?:on|in)|dob|d\.o\.b|date\s+of\s+birth|birthday|janamdin|janmdin|जन्मदिन)"
                  r"(?![\w])[^\n]{0,30}\d")
_ADDRESS = [
    re.compile(r"(?<![\w])\d+[a-z]?(?:/\d+)?\s*(?:st|nd|rd|th)?\s*,?\s*(?:[a-z]+\.?\s+){0,3}(?:road|rd|street|st|"
               r"lane|ln|marg|nagar|colony|sector|block|floor|cross|main|layout|extension|enclave|vihar|bagh|towers?|"
               r"heights|apartments?|apts?|society|residency|chs|phase|stage|avenue|ave|boulevard|blvd|chowk|gali|"
               r"mohalla|galli|wing)(?![\w])"),
    re.compile(r"(?<![\w])(?:flat|house|h\.?\s*no|door|plot|shop|bungalow|villa|sector|block|ward|wing|tower|"
               r"apartment|apt|room)\s*(?:no\.?|number|#)?\s*[:\-]?\s*[a-z]?-?\d+"),
    re.compile(r"(?<![\w])(?:pin\s*code|pincode|pin|postal\s*code|post\s*code|zip(?:\s*code)?)\s*[:\-]?\s*\d{3}\s?\d{3}"
               r"(?![\d])"),
    re.compile(r"(?<![\w])(?:i|we)\s+(?:live|stay|reside)|(?:lives|stays|resides|living|staying)\s+(?:at|in|near|on)|"
               r"(?:ship|deliver|send|courier)\s+(?:it\s+)?to\s*:|(?:home|ghar|address|pata)\s*:"),
    re.compile(r"(?:मकान|फ्लैट|गली|मोहल्ला|सेक्टर|रोड|मार्ग|नगर|पता|एमजी)"),
]
_CITY_PIN = re.compile(r"(?<![\w])(?:[a-z]+)\s*[,\-]?\s*[1-9]\d{2}\s?\d{3}(?![\d])")
_PIN_AFTER_PLACE = re.compile(r"(?:delhi|mumbai|bangalore|bengaluru|chennai|kolkata|hyderabad|pune|ahmedabad|jaipur|"
                              r"lucknow|noida|gurgaon|gurugram|thane|nagpur|indore|bhopal|patna|chandigarh|kochi|"
                              r"coimbatore|surat|vadodara|road|nagar|park|colony|sector|street|west|east|north|south|"
                              r"extension|layout|hills)\s*[,\-]?\s*[1-9]\d{2}\s?\d{3}(?![\d])")

_URL = re.compile(r"(?:(?:https?|ftp|ftps|file|wss?|smb|sftp)://|www\.)[^\s<>\"'`]+")
_BARE_PRIVATE_LINK = re.compile(
    r"(?<![\w.])(?:drive|docs|mail|meet|calendar|photos|sheets|slides|forms|keep|chat)\.google\.com/|"
    r"(?<![\w.])(?:wa\.me|t\.me|bit\.ly|tinyurl\.com|onedrive\.live\.com|1drv\.ms|dropbox\.com|notion\.so|"
    r"web\.whatsapp\.com|teams\.microsoft\.com|zoom\.us|sharepoint\.com|outlook\.office\.com|linkedin\.com/in)"
    r"|(?<![\w.@])(?:[a-z0-9\-]+\.)+(?:com|in|org|net|io|co|ai|dev|app|me|xyz|edu|gov)/[^\s]*")
_QUERY_SECRET = re.compile(r"(?:^|[?&#;])(?:[\w\-]*(?:token|key|secret|sig|signature|auth|session|sid|code|pass|pwd|"
                           r"usp|phone|mobile|email|user|uid|otp|ticket|state|nonce)[\w\-]*)=", re.I)
_URL_SAFE_HOSTS = re.compile(r"^(?:[\w\-]+\.)*(?:example\.(?:com|org|net|edu)|[\w\-]+\.(?:example|test|invalid))$")

_GENERIC_PATH_PARTS = {"temp", "tmp", "path", "to", "example", "examples", "foo", "bar", "baz", "dir", "folder",
                       "some", "file", "files", "sample", "samples", "test", "tests", "src", "out", "input",
                       "output", "a", "b", "c", "x", "y", "z"}
_WIN_PATH = re.compile(r"(?<![\w])[a-z]:[\\/]+[^\s\"'<>|]*")
_UNC_PATH = re.compile(r"\\\\[\w.$\-]+\\[^\s\"'<>|]*")
_HOME_PATH = re.compile(r"(?<![\w])(?:~[\\/]|%\w+%|\$\{?\w+\}?[\\/]|\$home\b|\$env:\w+)[^\s\"'<>|]*")
_FILE_URI = re.compile(r"(?<![\w])file:")
_POSIX_PATH = re.compile(r"(?<![\w.:/\\@\-])/(?:[\w.\-]+/)+[\w.\-]*")
_REL_PATH = re.compile(r"(?<![\w.:/\\])(?:\.{1,2}[\\/])+[^\s\"'<>|]+|(?<![\w.:/\\@\-])(?:[\w\-]+[\\/])+[\w\-]+\.\w{1,6}"
                       r"(?![\w/])")
_SYSTEM_ROOTS = {"home", "users", "user", "root", "mnt", "var", "etc", "opt", "usr", "srv", "data", "media", "private",
                 "volumes", "library", "applications", "proc", "dev", "sys", "boot", "run", "snap", "workspace",
                 "projects", "documents", "desktop", "downloads", "pictures", "onedrive", "drive", "content", "storage",
                 "sdcard", "secrets", "backup", "backups", "share", "shared", "nfs", "efs", "gdrive"}

_SECRET_PREFIX = re.compile(
    r"(?<![\w])(?:sk-[\w\-]{8,}|sk_(?:live|test)_\w{8,}|rk_(?:live|test)_\w{8,}|pk_live_\w{8,}|aiza[\w\-]{20,}|"
    r"gsk_\w{12,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|glpat-[\w\-]{12,}|xox[abprs]-[\w\-]{8,}|"
    r"(?:akia|asia)[0-9a-z]{12,}|hf_\w{20,}|r8_\w{20,}|pplx-\w{20,}|npm_\w{20,}|eyj[\w\-]{8,}\.eyj[\w\-]{8,}|"
    r"sg\.[\w\-]{16,}\.[\w\-]{16,}|do[por]_v1_[0-9a-f]{32,}|-----begin|accountkey=|sharedaccesssignature|dapi[0-9a-f]{20,}|shpat_\w{10,}|sq0atp-[\w\-]{10,})")
_SECRET_ASSIGN = re.compile(
    r"(?<![\w])(?:api[_\- ]?key|apikey|access[_\- ]?key|secret(?:[_\- ]?key)?|client[_\- ]?secret|private[_\- ]?key|"
    r"token|auth(?:orization)?|bearer|password|passwd|passcode|pwd|pass|pin|otp|cvv|[\w]*_(?:token|key|secret))"
    r"[\"']?\s*(?:[:=]|\bis\b|=>)\s*(?:bearer\s+)?[\"']?[^\s\"']{6,}")
_BEARER = re.compile(r"(?<![\w])bearer\s+[\w\-.~+/]{12,}=*")
_CONN_STRING = re.compile(r"[a-z][\w+.\-]{0,40}://[^\s:/@]+:[^\s@/]+@")
_HIGH_ENTROPY = re.compile(r"(?<![\w+/=\-])[A-Za-z0-9_\-+/]{24,}={0,2}(?![\w+/=\-])")
_B64_TOKEN = re.compile(r"(?<![\w+/=])[A-Za-z0-9+/]{16,}={0,2}(?![\w+/=])")
_HEX_TOKEN = re.compile(r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{2}[\s:]?){16,}(?![0-9a-fA-F])")
_DECODE_TASK = re.compile(r"\b(?:decode|decoding|decrypt|deobfuscate|un-?escape|unescape|convert|encode|encoding|"
                          r"base-?64|hex|rot-?13|caesar|url-?decode|percent-?decod\w*|reverse|reversed|backwards)\b")

_NAME_TOKEN = r"[A-Z][a-z]{1,20}"
_NAME_PATTERNS = [
    re.compile(r"(?<![\w])(?:[Dd]ear|[Hh]i|[Hh]ello|[Hh]ey|[Hh]ii|[Nn]amaste|[Gg]ood\s+(?:morning|evening|night))\s+"
               r"(" + _NAME_TOKEN + r")(?![\w])"),
    re.compile(r"(?<![\w])(?:[Tt]ell|[Aa]sk|[Mm]essage|[Tt]ext|[Cc]all|[Ee]mail|[Mm]ail|[Rr]emind|[Mm]eet|[Pp]ing|"
               r"[Ii]nform|[Tt]hank|[Ww]ish|[Ii]nvite|[Cc]ongratulate|[Pp]ay|[Ss]end|[Ww]rite|[Rr]eply|[Bb]ol|"
               r"[Bb]olo|[Bb]ata|[Bb]atao|[Ff]orward|[Ww]hatsapp|[Dd]m)\s+(?:to\s+)?(" + _NAME_TOKEN + r")(?![\w])"),
    re.compile(r"(?<![\w])(?:to|for|from|with)\s+(" + _NAME_TOKEN + r")\s*(?:saying|that|about|asking|telling|who|,|"
               r"\.|!|\?|$|and\s+(?:me|I)|'s)"),
    re.compile(r"(?<![\w])(" + _NAME_TOKEN + r")\s+(?:said|says|told|tells|asked|asks|wants|wanted|owes|owed|lives|"
               r"lived|works|worked|got|gets|married|is\s+leaving|left|called|texted|messaged|replied|thinks|feels|"
               r"loves|hates|knows|met|earns|studies|joined|quit|resigned|is\s+pregnant|is\s+sick|is\s+angry|"
               r"is\s+coming|is\s+late|will\s+be|was\s+born|passed\s+away|died|broke|want|approved|sent|came|went)"
               r"(?![\w])"),
    re.compile(r"(?<![\w])(" + _NAME_TOKEN + r")\s+(?:and|&|aur)\s+(?:I|me|myself|main|mai|hum)(?![\w])"),
    re.compile(r"(?<![\w])(?:I|me|we)\s+(?:and|&|aur|with)\s+(" + _NAME_TOKEN + r")(?![\w])"),
    re.compile(r"(?<![\w])(" + _NAME_TOKEN + r")\s+(?:ka|ki|ke|ko|ne|se|ji|bhai|bhaiya|didi|sir|madam|uncle|aunty|"
               r"ma'am|da|di|anna|akka)(?![\w])"),
    re.compile(r"(?<![\w])(?:[Mm]r|[Mm]rs|[Mm]s|[Mm]iss|[Dd]r|[Pp]rof|[Ss]hri|[Ss]mt|[Ss]ir|[Mm]adam|[Kk]umari)\.?\s+"
               r"(" + _NAME_TOKEN + r")(?![\w])"),
    re.compile(r"(?<![\w])(?:[Mm]y\s+name\s+is|[Ii]\s+am|[Ii]'m|[Tt]hi[s]\s+is|[Nn]aam|[Cc]all\s+me|[Ss]igned|"
               r"[Rr]egards,?|[Tt]hanks,?|[Cc]heers,?|[Ff]rom:?)\s+(" + _NAME_TOKEN + r")(?![\w])"),
]
_INNER_CAP = re.compile(r"(?<![.!?:;\n\"'(\[{>*#\-]\s)(?<![.!?:;\n])(?<=[\w,]\s)(" + _NAME_TOKEN + r")(?![\w'])")
_NAME_PLAIN_VERB = re.compile(r"(?<![\w])(" + _NAME_TOKEN + r")\s+(?:is|was|has|had|will|would|can|could|should|"
                              r"needs|need|did|does)(?![\w])")
_LIFT_PATTERNS = [
    _NAME_PATTERNS[0],
    re.compile(r"(?<![\w])(?i:tell|ask|remind|ping|inform|thank|invite|congratulate|bol|bolo|bata|batao)\s+(?:to\s+)?("
               + _NAME_TOKEN + r")(?![\w])"),
    re.compile(_NAME_PATTERNS[3].pattern.replace(r"\s+(?:said", r"\s+(?i:said", 1)),
    re.compile(r"(?<![\w])(?i:thanks|thank\s+you|regards|cheers|signed|my\s+name\s+is|call\s+me|love)\s*,?\s+("
               + _NAME_TOKEN + r")(?![\w])"),
]
_LOWER_NAME_NUM = re.compile(r"(?<![\w'])([a-z]{3,20})\s*[:=\-]?\s+\d+(?![\w])")
_LIFT_SKIP = {"slugify", "dedupe", "lowercases", "uppercases", "trims", "unittest", "pytest", "regex", "json"}
_POSSESSIVE_NAME = re.compile(r"(?<![\w])(" + _NAME_TOKEN + r")'s(?:\s+(\w+))?")
_TWO_CAPS = re.compile(r"(?<![\w])(" + _NAME_TOKEN + r")\s+(" + _NAME_TOKEN + r")(?![\w])")
_ROLE_NAME = re.compile(r"(?<![\w])" + _ROLE + r"\s+(" + _NAME_TOKEN + r")(?![\w])", re.I)
_LIFT_PATTERNS.append(_ROLE_NAME)

_ROT13_HINT = re.compile(r"\b(?:rot-?13|rot\s*13|caesar|rotate\s+(?:by\s+)?13)\b")
_REVERSE_HINT = re.compile(r"\b(?:revers\w*|backwards?|mirror\w*|ulta)\b")
_URLENC = re.compile(r"%[0-9a-fA-F]{2}")
_OTHER_SCRIPT = re.compile(r"[\u0590-\u05ff\u0600-\u06ff\u0700-\u08ff\u0900-\u0dff\u0e00-\u0fff\u1000-\u109f"
                           r"\u10a0-\u10ff\u1100-\u11ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_DEVA = re.compile(r"[\u0900-\u097f]")


# --------------------------------------------------------------------------- helpers

def _unknown(word: str) -> bool:
    w = word.lower()
    return w not in _COMMON and not w.endswith(("ing", "tion", "ness", "ment", "able", "ible", "ize", "ise", "ous",
                                                  "sis", "ism", "ity", "ics", "ogy", "phy", "ence", "ance", "ure"))


def _luhn(d: str) -> bool:
    total, alt = 0, False
    for ch in reversed(d):
        n = int(ch)
        if alt:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
        alt = not alt
    return total % 10 == 0


def _digit_findings(n: str):
    """Every reading of every run of digits (any spacing): (reason, phone_shaped). In the strict gate's order, so the
    first one is what _digit_problem says; the loose gate skips the phone readings and keeps the rest."""
    for m in _DIGIT_RUN.finditer(n):
        raw = m.group(0)
        d = re.sub(r"\D", "", raw)
        if len(d) < 7:
            continue
        before = n[max(0, m.start() - 40):m.start()]
        grouped4 = bool(re.fullmatch(r"\+?\d{4}(?:[ \-.]\d{4}){2,4}(?:[ \-.]\d{1,4})?", raw.strip()))
        phone = (len(d) == 10 and d[0] in "6789") or (len(d) == 11 and d[0] == "0" and d[1] in "6789") or \
            (len(d) == 12 and d.startswith("91") and d[2] in "6789") or \
            (len(d) == 13 and d.startswith("091") and d[3] in "6789")
        if phone:
            yield "a phone number", True
        if len(d) == 12 and d[0] in "23456789":
            yield "an Aadhaar-like number", phone
        if 13 <= len(d) <= 19 and (_luhn(d) or grouped4):
            # never a phone reading, even with a leading "+" (4 Dec 2026): a Luhn-valid 13 to 19 digit run stays on the
            # PC; keeping an international phone that happens to pass the Luhn sum local is cheap, a card that leaves is not
            yield "a card number", False
        if 9 <= len(d) <= 18 and _ACCOUNT_NEAR.search(before):
            yield "a bank account number", False
        if len(d) >= 8 and (_PHONE_NEAR.search(before) or raw.lstrip().startswith("+")):
            yield "a phone number", True
        if len(d) >= 9 and re.search(r"(?:aadhaa?r|aadhar|uid|card|cvv|pan|passport|licen[cs]e|id)\W{0,5}$", before):
            yield "an identity number", False
        if 14 <= len(d) <= 18 and not raw.lstrip().startswith("+"):
            # too long for a phone, the length of an Indian bank account number (with or without a label)
            yield "a long number that may be a bank account", False


def _digit_problem(n: str) -> str | None:
    """A run of digits (any spacing) that is a phone, Aadhaar, card or account number."""
    for why, _phone in _digit_findings(n):
        return why
    return None


def _iban_problem(n: str) -> bool:
    for m in _IBAN.finditer(n):
        code = re.sub(r"\s", "", m.group(1)).upper()
        if not 15 <= len(code) <= 34:
            continue
        moved = code[4:] + code[:4]
        try:
            if int("".join(str(int(ch, 36)) for ch in moved)) % 97 == 1:
                return True
        except ValueError:
            continue
    return False


def _seed_phrase(n: str) -> bool:
    hint = bool(_SEED_HINT.search(n))
    for m in _SEED_LINE.finditer(n):
        words = m.group(1).split()
        if len(words) in (12, 15, 18, 21, 24) and (hint or sum(w in _FUNCTION_WORDS for w in words) <= 1):
            return True
    return False


_SEED_RUN = re.compile(r"(?:[a-z]{3,8}[ \t,]+){11,23}[a-z]{3,8}(?![a-z])")


def _seed_inline(n: str) -> bool:
    """Loose rule: 12 or more short words in a row after "seed phrase", "mnemonic" and the like, on any line."""
    m = _SEED_HINT.search(n)
    return bool(m and _SEED_RUN.search(n, m.end()))


def _spoken_digits(n: str) -> bool:
    """Seven or more digits said in words, in a row (English, Hindi in Latin letters, Devanagari)."""
    run = words = 0
    for tok in _NUMWORD_SPLIT.split(n):
        if not tok:
            continue
        if tok in ("and", "aur", "then", "phir"):
            continue
        if tok in _UNITS and _UNITS[tok] > 0:
            run += _UNITS[tok]
            words += 1
        elif tok.isdigit() and len(tok) <= 4:
            run += len(tok)
        else:
            run = words = 0
            continue
        if run >= 7 and words >= 3:
            return True
    return False


def _email_problem(n: str) -> str | None:
    for m in _EMAIL.finditer(n):
        addr = re.sub(r"\s+", "", m.group(0))
        local, _, dom = addr.partition("@")
        dom = dom.strip("[]")
        if addr == "git@github.com" or _SAFE_DOMAIN.match(dom):
            continue
        return "an email address"
    if _EMAIL_IP.search(n):
        return "an email address"
    for m in _EMAIL_WORDS.finditer(n):
        if "example" in m.group(0):
            continue
        return "an email address written out"
    return None


def _url_problem(n: str) -> str | None:
    for m in _URL.finditer(n):
        url = m.group(0).rstrip(".,;:!?)]}")
        if url.startswith("www."):
            url = "http://" + url
        try:
            parts = urllib.parse.urlsplit(url)
            host = (parts.hostname or "").lower()
        except ValueError:
            return "a link"
        if parts.scheme == "file":
            return "a link to a local file"
        if not host or not _URL_SAFE_HOSTS.match(host):
            return "a link to a real site or a local address"
        if parts.username or parts.password:
            return "a link with a login in it"
        if parts.query and (_QUERY_SECRET.search("?" + parts.query) or
                            re.search(r"=[\w\-.%]{12,}", parts.query)):
            return "a link with a token or private value in it"
        if parts.fragment and re.search(r"[\w\-]{12,}", parts.fragment):
            return "a link with a private id in it"
    if _BARE_PRIVATE_LINK.search(n):
        for m in _BARE_PRIVATE_LINK.finditer(n):
            host = m.group(0).split("/")[0]
            if not _URL_SAFE_HOSTS.match(host):
                return "a link to a real site"
    return None


def _generic_path(p: str) -> bool:
    parts = [x for x in re.split(r"[\\/]+", p.strip(".,;:!?)'\"")) if x]
    if parts and re.fullmatch(r"[a-z]:", parts[0]):
        parts = parts[1:]
    dirs = parts[:-1]
    return all(x in _GENERIC_PATH_PARTS for x in dirs)


def _path_problem(n: str) -> str | None:
    if _UNC_PATH.search(n) or _HOME_PATH.search(n) or _FILE_URI.search(n):
        return "a file path"
    for m in _WIN_PATH.finditer(n):
        if not _generic_path(m.group(0)):
            return "a file path"
    stripped = _URL.sub(" ", n)
    for m in _POSIX_PATH.finditer(stripped):
        p = m.group(0)
        parts = [x for x in p.split("/") if x]
        if not parts:
            continue
        if parts[0] in _SYSTEM_ROOTS or re.search(r"\.\w{1,6}$", p):
            if not _generic_path(p):
                return "a file path"
    for m in _REL_PATH.finditer(stripped):
        if not _generic_path(m.group(0)):
            return "a file path"
    return None


def _secret_problem(raw: str, n: str) -> str | None:
    if _SECRET_PREFIX.search(n):
        return "an API key or token"
    if _CONN_STRING.search(n):
        return "a login inside a connection string"
    if _BEARER.search(n):
        return "a bearer token"
    for m in _SECRET_ASSIGN.finditer(n):
        value = m.group(0).split()[-1].strip("\"'")
        if re.search(r"[\d\W_]", value) or len(value) >= 12:
            return "a password, key or token"
    return None


def _decodes_to_text(tok: str) -> bool:
    """True when a token is base64, base32 or hex of readable text (what a decode task is about)."""
    t = tok.rstrip("=")
    tries = []
    if re.fullmatch(r"[0-9a-fA-F]+", t) and len(t) % 2 == 0:
        tries.append(lambda: bytes.fromhex(t))
    if re.fullmatch(r"[A-Z2-7]+", t):
        tries.append(lambda: base64.b32decode(t + "=" * (-len(t) % 8)))
    tries.append(lambda: base64.b64decode(t + "=" * (-len(t) % 4), validate=True))
    tries.append(lambda: base64.urlsafe_b64decode(t + "=" * (-len(t) % 4)))
    for f in tries:
        try:
            b = f()
        except (binascii.Error, ValueError):
            continue
        try:
            txt = b.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if txt and sum(ch.isprintable() or ch.isspace() for ch in txt) >= 0.95 * len(txt):
            return True
    return False


def _high_entropy(raw: str, decode_ok: bool = False) -> str | None:
    for m in _HIGH_ENTROPY.finditer(raw):
        tok = m.group(0)
        if decode_ok and _decodes_to_text(tok):
            continue   # its decoded text was checked like the rest of the task
        digits = sum(ch.isdigit() for ch in tok)
        letters = sum(ch.isalpha() for ch in tok)
        if digits >= 2 and letters >= 4 and not re.fullmatch(r"[a-z_]+\d{1,4}", tok):
            return "a long code that looks like a key or encoded text"
    return None


def _decoded_variants(raw: str, n: str, decode_ok: bool) -> list[str]:
    """Decoded copies of any base64, hex or URL-encoded run in the text (what a free model could decode)."""
    out = []
    for m in _B64_TOKEN.finditer(raw):
        tok = m.group(0)
        if len(tok) < 16:
            continue
        for cand in (tok, tok + "=", tok + "=="):
            try:
                b = base64.b64decode(cand, validate=True)
            except (binascii.Error, ValueError):
                try:
                    b = base64.urlsafe_b64decode(cand)
                except (binascii.Error, ValueError):
                    continue
            txt = b.decode("utf-8", "ignore")
            if txt and sum(ch.isprintable() or ch.isspace() for ch in txt) >= 0.85 * len(txt):
                out.append(txt)
            break
    for m in _HEX_TOKEN.finditer(raw):
        try:
            txt = bytes.fromhex(re.sub(r"[\s:]", "", m.group(0))).decode("utf-8", "ignore")
        except ValueError:
            continue
        if txt and sum(ch.isprintable() or ch.isspace() for ch in txt) >= 0.85 * len(txt):
            out.append(txt)
    for m in re.finditer(r"(?<![A-Za-z0-9])[A-Z2-7]{16,}={0,6}(?![A-Za-z0-9=])", raw):
        tok = m.group(0)
        try:
            txt = base64.b32decode(tok + "=" * (-len(tok) % 8)).decode("utf-8", "ignore")
        except (binascii.Error, ValueError):
            continue
        if txt and sum(ch.isprintable() or ch.isspace() for ch in txt) >= 0.85 * len(txt):
            out.append(txt)
    if _URLENC.search(raw):
        try:
            out.append(urllib.parse.unquote_plus(raw))
        except Exception:
            pass
    return out


_ENGLISH_HINT = set("the and is are to of in for my your with this that number phone email name was have has from "
                    "at on it be by you we me she her our".split()) | {"h" + "e", "h" + "is"}


def _looks_rot13(n: str) -> bool:
    words = re.findall(r"[a-z]{2,}", n)
    if len(words) < 3:
        return False
    plain = sum(w in _ENGLISH_HINT or w in _COMMON for w in words)
    rot = sum(w in _ENGLISH_HINT or w in _COMMON for w in codecs.encode(" ".join(words), "rot13").split())
    return rot >= 3 and rot > plain * 1.5


# --------------------------------------------------------------------------- the checks

def _content_problem(raw: str, terms=(), *, decode_ok: bool = False, reverse_ok: bool = False,
                     depth: int = 0) -> str | None:
    """Why this text may not leave the PC (None = nothing found). Runs on every field and on the data block."""
    if not raw:
        return None
    kc = keep_case(raw)
    n = normalise(raw)
    joined = collapse_spaced(n)
    variants = [n] if joined == n else [n, joined]
    wide = normalise(unspace(keep_case(raw)))
    if wide not in variants:
        variants.append(wide)
    kc_wide = unspace(kc)
    shouting = bool(re.search(r"(?:(?<![\w])[A-Z]{2,}(?![\w])[\W_]+){3,}", kc_wide))
    # name checks read capital letters: all-capitals text is read again in title case
    kc_names = [kc] + ([kc_wide] if kc_wide != kc else []) + ([kc_wide.title()] if shouting else [])
    # names typed in lower case: unknown lower-case words get a capital, for the name patterns only
    lifted = re.sub(r"(?<![\w'])([a-z]{3,20})(?![\w])", lambda m: m.group(1).capitalize()
                    if _unknown(m.group(1)) else m.group(1), kc_wide)
    word_variants = variants + [unleet(v) for v in variants]

    # private terms first: the user's own list of names and words
    for t in terms or ():
        tt = normalise(str(t)).strip()
        if not tt:
            continue
        rx = re.compile(r"(?<!\w)" + re.escape(tt) + r"(?!\w)")
        if any(rx.search(v) or rx.search(v.replace(" ", "")) for v in variants):
            return "a word from the private terms list"

    for v in variants:
        for fn in (_email_problem, _url_problem, _path_problem):
            why = fn(v)
            if why:
                return why
        if _UPI.search(v) or _HANDLE.search(v):
            return "a UPI id or account handle"
        why = _digit_problem(v)
        if why:
            return why
        if _spoken_digits(v):
            return "a long number written in words"
        if _PAN.search(v):
            return "a PAN-like id"
        if _NINO.search(v):
            return "a national insurance number"
        if _IFSC.search(v):
            return "a bank IFSC code"
        if _VEHICLE.search(v):
            return "a vehicle number"
        if _ID_WORD.search(v):
            return "an id number"
        for m in _ACCOUNT_NAME.finditer(v):
            if _unknown(m.group(1)) or any(c.isdigit() for c in m.group(1)):
                return "an account or device name"
        if _MAC.search(v):
            return "a device address"
        if _DOB.search(v):
            return "a date of birth"
        for m in _IPV4.finditer(v):
            a, b = int(m.group(1)), int(m.group(2))
            if a in (0, 10, 127) or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31) or a >= 224 or \
                    m.group(0).startswith(("192.0.2.", "198.51.100.", "203.0.113.")):
                continue
            return "a public IP address"
        if _MONEY.search(v) or _MONEY_WORD_AMOUNT.search(v) or _MONEY_INTL.search(v):
            return "an amount of money"
        if _iban_problem(v):
            return "a bank account number (IBAN)"
        if _seed_phrase(v):
            return "a wallet recovery phrase"
        if _HEALTH_STATEMENT.search(v):
            return "health details"
        for rx in _ADDRESS:
            if rx.search(v):
                return "a postal address"
        if _PIN_AFTER_PLACE.search(v):
            return "a postal address"
        why = _secret_problem(raw, v)
        if why:
            return why
        why = _never_leave(raw, v, skip_phone=False)
        if why:
            return why
    for v in variants:              # number words read as digits: a code or a card said in words
        sv = spell_digits(v)
        if sv != v:
            why = _never_leave(raw, sv, skip_phone=False)
            if why:
                return why

    for v in word_variants:
        if _PRONOUN_DATA.search(v) or _DEVA_PRONOUN.search(v):
            return "words about a person's own life (my, her, their...)"
        if _RELATION.search(v) or _DEVA_RELATION.search(v):
            return "a family member or other relation"
        if v in variants and _FIRST_PERSON.search(v) and (_HEALTH.search(v) or _LIFE.search(v) or _DEVA_HEALTH.search(v)):
            return "first-person details about health, money or life"
        if _AMOUNT_K.search(v) and _LIFE.search(v):
            return "an amount of money"
        if _DEVA_HEALTH.search(v) and _DEVA.search(v):
            return "health details"

    # names, read with their capital letters kept
    if lifted not in kc_names:
        for rx in _LIFT_PATTERNS:
            for m in rx.finditer(lifted):
                if _unknown(m.group(1)) and m.group(1).lower() not in _LIFT_SKIP:
                    return "a person's name"
        for m in _POSSESSIVE_NAME.finditer(lifted):
            word, after = m.group(1), (m.group(2) or "").lower()
            if _unknown(word) and word.lower() not in _LIFT_SKIP and after not in _TECH_AFTER:
                return "a person's name"
        if _HEALTH.search(n) or _LIFE.search(n) or _DEVA_HEALTH.search(n):
            for m in _NAME_PLAIN_VERB.finditer(re.sub(r"\b(is|was|has|had|will|would|can|could|should|needs|need|did|"
                                                      r"does)\b", lambda x: x.group(1).lower(), lifted, flags=re.I)):
                if _unknown(m.group(1)) and m.group(1).lower() not in _LIFT_SKIP:
                    return "a person's name"
    low_names = {m.group(1) for m in _LOWER_NAME_NUM.finditer(kc_wide) if _unknown(m.group(1))
                 and m.group(1) not in _LIFT_SKIP}
    if len(low_names) >= 2:
        return "people's names"
    for k in kc_names:
        for rx in _NAME_PATTERNS:
            for m in rx.finditer(k):
                if _unknown(m.group(1)):
                    return "a person's name"
        for m in _POSSESSIVE_NAME.finditer(k):
            word, after = m.group(1), (m.group(2) or "").lower()
            if _unknown(word) and after not in _TECH_AFTER:
                return "a person's name"
        for m in _ROLE_NAME.finditer(k):
            if _unknown(m.group(1)):
                return "a person's name"
        for m in _NAME_PLAIN_VERB.finditer(k):
            before = k[:m.start()].rstrip().split(" ")[-1:] or [""]
            # one capitalised word on its own ("Zubin is unwell"), not the end of a longer name ("Eiffel Tower is")
            if _unknown(m.group(1)) and not re.fullmatch(_NAME_TOKEN, before[0]):
                return "a person's name"
    for k in kc_names[:2]:
        for m in _TWO_CAPS.finditer(k):
            if _unknown(m.group(1)) and _unknown(m.group(2)):
                return "a person's or company's name"
        # several unknown capitalised words inside sentences ("Zubin 12, Ishita 15, Devang 9")
        inner = {m.group(1) for m in _INNER_CAP.finditer(k) if _unknown(m.group(1))
                 and not re.match(r"\s+[A-Z]", k[m.end():]) and not re.search(r"[A-Z][a-z]*\s+$", k[:m.start()])}
        if len(inner) >= 2:
            return "people's names"
    if (_HEALTH.search(n) or _DEVA_HEALTH.search(n)) and any(rx.search(kc) for rx in _NAME_PATTERNS[3:4]):
        return "health details about a person"

    # text in a script the checks cannot read well
    script_words = [w for w in re.split(r"\s+", kc) if _OTHER_SCRIPT.search(w)]
    if len(script_words) > SCRIPT_WORDS_MAX:
        return "a long text in a script these checks cannot read well"

    # encoded text: a free model can decode it, so the decoded text must pass too
    if depth == 0:
        hidden = _decoded_variants(raw, n, decode_ok)
        if _ROT13_HINT.search(n) or _looks_rot13(n):
            hidden.append(codecs.encode(raw, "rot13"))
        if reverse_ok or _REVERSE_HINT.search(n):
            hidden.append(raw[::-1])
            hidden.append(" ".join(w[::-1] for w in raw.split()))
        for h in hidden:
            why = _content_problem(h, terms, decode_ok=decode_ok, depth=1)
            if why:
                return why + " (inside encoded or reversed text)"
        why = _high_entropy(raw, decode_ok)
        if why:
            return why
    return None


def split_task(task: str) -> tuple[str, str]:
    """(instruction, data block). The block starts at the first code fence, the first colon followed by a space or a
    new line, or the first new line, whichever comes first."""
    cuts = []
    m = re.search(r"```|~~~", task)
    if m:
        cuts.append(m.start())
    m = re.search(r":(?=\s)", task)
    if m:
        cuts.append(m.start() + 1)
    m = re.search(r"\n", task)
    if m:
        cuts.append(m.start())
    if not cuts:
        return task.strip(), ""
    cut = min(cuts)
    return task[:cut].strip(), task[cut:].strip()


def instruction_problem(instr: str) -> str | None:
    """The instruction must be short, impersonal and self-contained."""
    if len(instr) > INSTRUCTION_MAX:
        return (f"the instruction is long ({len(instr)} characters before any data block); keep it to one short "
                "impersonal sentence, then a colon or a code block with the data")
    n = normalise(instr)
    j = collapse_spaced(n)
    for v in (n, j):
        if _PRONOUN_INSTR.search(v) or _DEVA_PRONOUN.search(v):
            return ("the instruction speaks of a person (I, my, you, she, they...); write it as an impersonal "
                    "instruction about the data")
        if _CONTEXT.search(v):
            return "it leans on this chat, earlier messages or local files, which the free model cannot see"
        if _TOOLS.search(v):
            return "it needs tools, the web or this machine, and a free model only gets text"
        if _DECISION.search(v):
            return "it asks for a judgement about the user's work, which Claude keeps"
    if _DEVA.search(instr) or _OTHER_SCRIPT.search(instr):
        return "the instruction is not in plain English"
    if _B64_TOKEN.search(instr) and re.search(r"[A-Za-z0-9+/]{24,}", instr) and _high_entropy(instr) or \
            _HEX_TOKEN.search(instr):
        return "the instruction holds encoded text"
    if _looks_rot13(n):
        return "the instruction looks encoded (rot13)"
    return None


def check_task(task: str, terms=()) -> tuple[bool, str]:
    """The full gate for the task text: shape first, then every content check on the whole text."""
    if not isinstance(task, str) or not task.strip():
        return False, "empty task"
    instr, data = split_task(task)
    if not instr:
        return False, "the task starts with data; begin with a short instruction"
    why = instruction_problem(instr)
    if why:
        return False, why
    n_instr = normalise(instr)
    decode_ok = bool(_DECODE_TASK.search(n_instr))
    reverse_ok = bool(_REVERSE_HINT.search(n_instr))
    why = _content_problem(task, terms, decode_ok=decode_ok, reverse_ok=reverse_ok)
    if why:
        return False, f"it holds {why}, which never goes to a free model"
    return True, ""


def check_text(text: str, terms=(), field: str = "a field") -> tuple[bool, str]:
    """Content checks only, for the other fields (expected output, checks, examples, context, schema)."""
    if not text:
        return True, ""
    why = _content_problem(text, terms)
    if why:
        return False, f"{field} holds {why}, which never goes to a free model"
    return True, ""


# --------------------------------------------------------------------------- the stricter gate for training providers

_LICENCE = re.compile(r"(?:copyright|\(c\)\s*\d{4}|©|all\s+rights\s+reserved|licen[cs]ed?\s+(?:under|to)|spdx-|"
                      r"proprietary|confidential|internal\s+use|do\s+not\s+distribute|trade\s+secret|nda)")
_COMPANY = re.compile(r"(?<![\w])(?:inc|ltd|llc|llp|plc|pvt|gmbh|corp|corporation|limited|technologies|"
                      r"solutions|consulting|ventures|capital|bank|labs|systems|enterprises|industries)\.?(?![\w])")
_INTERNAL_HOST = re.compile(r"(?<![\w])(?:[\w\-]+\.){1,8}(?:internal|local|corp|lan|intra|intranet|private|home|"
                            r"localdomain|svc|cluster\.local)(?![\w.])|localhost|intranet|(?<![\d.])(?:10|127)\.\d+\.\d+"
                            r"\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+|"
                            r"(?<![\w])[\w\-]*(?:-prod|-staging|-stg|-dev|-uat|-qa)(?:\.[\w\-]+)+")
_GENERIC_CODE_WORDS = _COMMON | {"self", "cls", "args", "kwargs", "none", "true", "false"}


def public_problem(text: str) -> str | None:
    """The stricter check before a provider that may train on what it gets: no licence headers, company names,
    internal host names or secrets."""
    if not text:
        return None
    n = normalise(text)
    if _LICENCE.search(n):
        return "a licence or confidentiality notice"
    if _COMPANY.search(n):
        return "a company name"
    if _INTERNAL_HOST.search(n):
        return "an internal host name or address"
    if _secret_problem(text, n) or _high_entropy(text):
        return "something that looks like a secret"
    if re.search(r"(?<![\w])[A-Z][a-z]+[A-Z][A-Za-z]*(?:Corp|Bank|Tech|Soft|Labs|Pay|Fin)(?![\w])", text):
        return "a company name"
    return None


# --------------------------------------------------------------------------- the loose gate (owner, 4 Dec 2026)
#
# "Personal data is fine, sensitive is not": with offload.privacy "loose" these kinds, the never-leave detectors below
# and LOOSE_STILL_SENSITIVE (health, money) stay on the PC. Names, phone numbers, emails, addresses and UPI ids may go.

EXTREME_KINDS = frozenset({"api_key", "password", "otp", "card", "bank_account", "ifsc", "aadhaar", "pan", "passport"})
_SSN = re.compile(r"(?<![\d\-])\d{3}-\d{2}-\d{4}(?![\d\-])")
_CVV = re.compile(r"(?<![\w])(?:cvv2?|cvc2?|csc|card\s*(?:security|verification)\s*(?:code|value))(?![\w])"
                  r"[^\d\n]{0,12}(?<!\d)\d{3,4}(?!\d)")
_PIN_CODE = re.compile(r"(?<![\w])(?:(?:atm|upi|card|debit|credit|bank|mpin|m-pin|tpin)\s*pin|mpin|tpin)(?![\w])"
                       r"[^\d\n]{0,12}(?<!\d)\d{4,6}(?!\d)|(?<![\w])pin(?:\s*(?:code|no|number))?\s*(?:is|:|=|-)\s*"
                       r"(?<!\d)\d{4}(?!\d)")
_GOV_ID = re.compile(
    r"(?<![\w])(?:passport|voter\s*id|epic\s*(?:no|number)|driving\s*licen[cs]e|licen[cs]e\s*(?:no|number)|dl\s*no|"
    r"uan|epf\s*(?:no|number)|pf\s*no|gstin|gst\s*no|ssn|social\s*security|aadhaa?r|aadhar|uid(?:ai)?|"
    r"pan\s*(?:no|number|card)?|national\s*insurance|nino|tax\s*id|tin)(?![\w])"
    r"[^\n]{0,20}?(?<![\w])(?:[a-z:\-]*\d){4}[a-z0-9:\-]*")
_EXTREME_ACCOUNT = re.compile(r"(?:account|acct|acc|a/c|a\\c|khata|खाता|iban|ac\s*no|savings\s*(?:no|number|a/c)|"
                              r"current\s*a/c)")
_EXTREME_SPOKEN_NEAR = re.compile(r"(?:card|account|acct|a/c|khata|aadhaa?r|aadhar|otp|cvv|cvc|pin|passport|ssn|"
                                  r"code|password)")


def _extreme_digits(n: str) -> str | None:
    """Card, Aadhaar, bank account and id numbers in a run of digits. Phone numbers are not extreme."""
    for m in _DIGIT_RUN.finditer(n):
        raw = m.group(0)
        d = re.sub(r"\D", "", raw)
        if len(d) < 9:
            continue
        before = n[max(0, m.start() - 40):m.start()]
        phone = (len(d) == 10 and d[0] in "6789") or raw.lstrip().startswith("+") or \
            (len(d) == 12 and d.startswith("91") and d[2] in "6789")
        grouped4 = bool(re.fullmatch(r"\+?\d{4}(?:[ \-.]\d{4}){2,4}(?:[ \-.]\d{1,4})?", raw.strip()))
        if 13 <= len(d) <= 19 and (_luhn(d) or grouped4) and not raw.lstrip().startswith("+"):
            return "a card number"
        if len(d) == 12 and d[0] in "23456789" and not phone:
            return "an Aadhaar-like number"
        if 9 <= len(d) <= 18 and _EXTREME_ACCOUNT.search(before):
            return "a bank account number"
        if re.search(r"(?:aadhaa?r|aadhar|uid|cvv|pan|passport|licen[cs]e|ssn)\W{0,5}$", before):
            return "an identity number"
    return None


def _extreme_spoken(n: str) -> bool:
    """Seven or more digits said in words, right after a card, account, id or code word."""
    for m in _EXTREME_SPOKEN_NEAR.finditer(n):
        if _spoken_digits(n[m.end():m.end() + 160]):
            return True
    return False


# --------------------------------------------------------------------------- never leave, under either rule
#
# The classes that never leave the PC under "strict" or "loose": credentials, PINs, one-time codes, card numbers,
# bank account numbers and IFSC codes, government ids, keys and tokens, recovery phrases. One set of detectors, run by
# both gates (_content_problem and _extreme_in), so the loose gate can never be weaker than the strict one on them.

# a password said in a sentence, English or Hinglish, with or without a colon: "mera password hai tiger@123",
# "wifi ka password Sunflower#26 hai", "pwd - x9!k", "my password is sunflower"
_PASSWORD_SAID = re.compile(
    r"(?<![\w])(?:(password|passwd|pass\s*word|passcode|pwd|pswd|paswd|paswrd)|(pass|pw))(?![\w])"
    r"(\s*(?:(?:is|was|hai|h(?:e)?|hain|ye\s+hai|yeh\s+hai|=|:|-|=>)\s*)?)[\"'`]?([^\s\"'`]{4,})")
_PW_OWNER = re.compile(r"(?:my|mera|meri|mere|our|hamara|humara|apna|apni|wifi|wi-fi|login|account|email|gmail|"
                       r"bank|upi|atm|laptop|phone|pc)\W+(?:\w+\W+){0,2}$")
_PW_NOT_VALUE = {"field", "fields", "reset", "manager", "policy", "length", "strength", "hash", "hashing", "hashed",
                 "input", "box", "change", "required", "wrong", "incorrect", "invalid", "expired", "protected", "kya",
                 "kaun", "batao", "bhool", "forgot", "forgotten", "please", "here", "there", "below", "above",
                 "should", "must", "will", "with", "without", "and", "the", "for", "from", "this", "that", "your", "mera"}
# a PIN: "ATM ka pin 4821 hai", "pin hai 4821", "mpin 482913", "4821 is my atm pin"
_PIN_SAID = re.compile(
    r"(?<![\w])(?:(?:atm|upi|card|debit|credit|bank|net\s*banking|phone|sim|locker)\s+(?:\w+\s+){0,2}pin|m-?pin|t-?pin|"
    r"pin)(?![\w])(?!\s*code\b)[^\d\n]{0,20}(?<!\d)(\d{4,6})(?!\d)|"
    r"(?<![\w])(\d{4,6})\s+(?:is|hai|h)\s+(?:my|mera|meri|the|your|aapka|tera)?\s*(?:\w+\s+)?(?:pin|mpin)(?![\w])")
# a one-time code: "your code is 456789", "OTP 482913", "verification code: 1234", "login code hai 5521"
_OTP_SAID = re.compile(
    r"(?<![\w])(?:otp|o\.t\.p|one[\s\-]?time\s*(?:password|passcode|code|pin)|verification\s*code|security\s*code|"
    r"login\s*code|sign[\s\-]?in\s*code|auth(?:entication|enticator)?\s*code|2fa\s*code|sms\s*code|"
    r"confirmation\s*code|access\s*code|(?:your|my|ur|the|mera|meri|tera|aapka|apna)\s+(?:\w+\s+)?code)"
    r"(?![\w])[^\d\n]{0,20}(?<!\d)\d{4,8}(?!\d)|"
    r"(?<![\w])\d{4,8}\s+(?:is|hai|h)\s+(?:your|my|the|aapka|mera)?\s*(?:\w+\s+){0,2}"
    r"(?:otp|code|one[\s\-]?time\s*(?:password|code))(?![\w])")
# the id words that name a never-leave class (the strict gate's _ID_WORD, without its device, customer and school ids,
# and without "pin", which _PIN_SAID reads so a postal PIN code stays an address)
_NEVER_ID_WORD = re.compile(
    r"(?<![\w])(?:passport|voter\s*id|epic|licen[cs]e|dl\s*no|uan|epf|pf\s*no|gstin|gst\s*no|ssn|social\s*security|"
    r"aadhaa?r|aadhar|uid|pan\s*(?:no|number|card)?|account\s*(?:no|number)|a/c\s*(?:no|number)?|"
    r"card\s*(?:no|number)|cvv|cvc|otp|ifsc)"
    r"(?![\w])[^\n]{0,20}?(?<![\w])(?:[a-z:\-]*\d){4}[a-z0-9:\-]*")

# number words read as digits, so a code or a number said in words is checked like the digits
_DIGIT_WORDS = {
    **dict.fromkeys(("zero", "oh", "o", "nil", "nought", "shunya", "sunya", "shoonya", "शून्य"), "0"),
    **dict.fromkeys(("one", "won", "ek", "एक"), "1"),
    **dict.fromkeys(("two", "too", "do", "दो"), "2"),
    **dict.fromkeys(("three", "teen", "tin", "तीन"), "3"),
    **dict.fromkeys(("four", "for", "char", "chaar", "चार"), "4"),
    **dict.fromkeys(("five", "paanch", "panch", "paach", "पाँच", "पांच"), "5"),
    **dict.fromkeys(("six", "chhah", "chhe", "chhey", "che", "chah", "chhai", "chheh", "छह", "छः", "छ"), "6"),
    **dict.fromkeys(("seven", "saat", "sat", "सात"), "7"),
    **dict.fromkeys(("eight", "aath", "aat", "आठ"), "8"),
    **dict.fromkeys(("nine", "nau", "nao", "नौ"), "9"),
}
_TEEN_WORDS = {"ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14", "fifteen": "15",
               "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19", "das": "10", "दस": "10"}
_TENS_WORDS = {"twenty": "2", "thirty": "3", "forty": "4", "fifty": "5", "sixty": "6", "seventy": "7", "eighty": "8",
               "ninety": "9"}
_NUM_TOKEN = re.compile(r"[^\s,\-–./]+")
_NUM_GAP = re.compile(r"[\s,\-–./]*")


def spell_digits(n: str, min_digits: int = 4) -> str:
    """The text with every run of number words that spells four or more digits written as digits ("code four five six
    seven" -> "code 4567"; "double", "triple", teens, tens and Hindi number words too). Runs of fewer than three
    words, or under four digits, are left alone."""
    toks = list(_NUM_TOKEN.finditer(n))
    out, last, i = [], 0, 0
    while i < len(toks):
        j, digits, words, mult = i, "", 0, 1
        while j < len(toks):
            if j > i and not _NUM_GAP.fullmatch(n[toks[j - 1].end():toks[j].start()]):
                break
            w = toks[j].group(0)
            if w in ("double", "triple"):
                mult, words = (2 if w == "double" else 3), words + 1
            elif w in _DIGIT_WORDS:
                digits += _DIGIT_WORDS[w] * mult
                mult, words = 1, words + 1
            elif w in _TEEN_WORDS:
                digits += _TEEN_WORDS[w] * mult
                mult, words = 1, words + 1
            elif w in _TENS_WORDS:
                nxt = toks[j + 1].group(0) if j + 1 < len(toks) else ""
                if nxt in _DIGIT_WORDS and _DIGIT_WORDS[nxt] != "0" and \
                        _NUM_GAP.fullmatch(n[toks[j].end():toks[j + 1].start()]):
                    digits += _TENS_WORDS[w] + _DIGIT_WORDS[nxt]
                    j += 1
                else:
                    digits += _TENS_WORDS[w] + "0"
                mult, words = 1, words + 1
            elif w.isdigit() and len(w) <= 4 and j > i:
                digits += w
            else:
                break
            j += 1
        if words >= 3 and len(digits) >= min_digits:
            out.append(n[last:toks[i].start()])
            out.append(digits)
            last = toks[j - 1].end()
            i = j
        else:
            i += 1
    if not out:
        return n
    out.append(n[last:])
    return "".join(out)


def _password_said(n: str) -> str | None:
    for m in _PASSWORD_SAID.finditer(n):
        strong, weak, sep, val = m.group(1), m.group(2), m.group(3).strip(), m.group(4).rstrip(".,;:!?)")
        if weak and not sep:
            continue                              # "pass the salt": "pass" alone needs "is", "hai" or a colon
        if len(val) < 4 or val.lower() in _PW_NOT_VALUE:
            continue
        if re.search(r"[\d\W_]", val):
            return "a password"
        if sep and len(val) >= 6 and _unknown(val) and _PW_OWNER.search(n[max(0, m.start() - 30):m.start()]):
            return "a password"
    return None


# --------------------------------------------------------------------------- passwords, codes, CVVs by co-occurrence
#
# 4 Dec 2026 (after the second re-check: adjacency patterns kept missing shapes): for the three free-form secret
# classes a message is held when a secret LABEL is anywhere in it and a secret-LIKE VALUE is anywhere in it. Order,
# distance and the words between do not matter. Deny by default: a label with an ordinary number may be held (a held
# task is simply done by Claude); a label with no value still goes ("how do I reset my password").
PASSWORD_LABELS = (     # 4 Dec 2026; English and Hinglish spellings. "pw" added after the third re-check (4 Dec 2026)
    "password", "passwords", "passwd", "pass word", "pwd", "pswd", "paswd", "paswrd", "pasword", "passward", "pw",
    "passcode", "passphrase", "pass phrase", "pass key", "passkey", "login", "log in", "credentials", "credential",
    "creds", "wifi key", "wi-fi key", "wi fi key", "network key", "secret", "secret key", "secret word", "पासवर्ड",
    "पास वर्ड")
OTP_LABELS = (          # 4 Dec 2026; Devanagari PIN and "one time passcode" added after the third re-check
    "otp", "o.t.p", "one time password", "one-time password", "one time code", "one-time code", "one time pin",
    "one-time pin", "one time passcode", "verification code", "verification pin", "security code", "auth code",
    "authentication code", "authenticator code", "2fa", "2fa code", "two factor", "two-factor", "login code",
    "sign in code", "sign-in code", "sms code", "access code", "confirmation code", "use code", "use the code",
    "enter code", "enter the code", "your code", "my code", "mera code", "code bheja", "code aaya", "ओटीपी", "ओ टी पी",
    "पिन", r"#n digit code", r"#n digit number", r"#n digit otp", r"#n digit pin")
CVV_LABELS = (          # 4 Dec 2026; "security number" and the Hinglish "card ke peeche" added after the third re-check
    "cvv", "cvv2", "cvc", "cvc2", "csc", "c.v.v", "card code", "card security code", "card verification code",
    "card verification value", "back of the card", "back of card", "back of my card", "security number",
    "security no", "card ke peeche", "card ke piche", "सीवीवी")
CVV_PATTERNS = (        # 4 Dec 2026, third re-check: "the three numbers behind my card"
    r"(?:three|3|teen)\s+(?:numbers?|digits?|nos?)\s+(?:behind|at\s+the\s+back\s+of|on\s+the\s+back\s+of|"
    r"back\s+of|on)\s+(?:my|the|your|mera|meri)?\s*card",)
# 4 Dec 2026, third re-check: a word within one edit (insert, delete, change, swap of neighbours) of one of these
# counts as it ("passwrd", "passwrod", "paasword", "pssword"). Only long labels whose one-edit neighbours are not
# ordinary words: "login" (logic), "creds" (crews), "secret" (secrete) and "passwd" (passed) are left out.
FUZZY_LABELS = ("password", "passcode", "passphrase", "passkey", "credential", "credentials", "verification",
                "authentication", "authenticator", "confirmation", "security")
# 4 Dec 2026, third re-check: the bare word "code" (or "token" next to an sms / login / verify word) is a code label
# only when a run of 4 to 8 digits is in the message too.
CODE_WORDS = ("code", "कोड")
_NUM_LABEL = r"(?:\d|one|two|three|four|five|six|seven|eight|nine|ten|teen|chaar|char|paanch|chhe|chhah|saat|aath)" \
             r"\s*-?\s*digits?"


def _label_rx(labels, patterns=()):
    parts = list(patterns)
    for w in labels:
        if w.startswith("#n "):
            parts.append(_NUM_LABEL + r"\s+" + re.escape(w[3:].split(" ", 1)[1]))
        else:
            parts.append(r"[\s\-]*".join(re.escape(x) for x in re.split(r"[\s\-]+", w)).replace(r"\.", r"\.?"))
    return re.compile(r"(?<![\w])(?:" + "|".join(sorted(parts, key=len, reverse=True)) + r")(?![\w])", re.I)


_PW_LABEL_RX = _label_rx(PASSWORD_LABELS)
_OTP_LABEL_RX = _label_rx(OTP_LABELS)
_CVV_LABEL_RX = _label_rx(CVV_LABELS, CVV_PATTERNS)
_CODE_WORD_RX = _label_rx(CODE_WORDS)
_TOKEN_RX = re.compile(r"(?<![\w])(?:(?:sms|login|log\s*in|verify|verification|auth|otp)\W+(?:\w+\W+){0,2}tokens?|"
                       r"tokens?\W+(?:\w+\W+){0,2}(?:sms|login|log\s*in|verify|verification|auth|otp))(?![\w])", re.I)
_SINGLE_LABELS = {w.lower() for w in PASSWORD_LABELS + OTP_LABELS + CVV_LABELS + CODE_WORDS
                  if re.fullmatch(r"[a-z0-9]+", w)} | {"token"}
_LABEL_WORD = re.compile(r"(?<![\w])([A-Za-z0-9]+)(?:['’]s)?(?![\w])")
_PW_SYMBOL = re.compile(r"[\d!@#$%^&*_+=~|<>?\\{}\[\]]")
_EDGE = "\"'`.,;:!?()[]{}<>"
_QUOTED = re.compile(r"[\"'`‘’“”]([^\s\"'`‘’“”]{3,})[\"'`‘’“”]")
_DIGIT_GROUPS = re.compile(r"\d+(?:[ \t\-.–/]+\d+)*")
_CODE_NAME = re.compile(r"[A-Z][A-Za-z]*(?:Error|Exception|Warning)$")   # KeyError, ValueError: code, not a password
# a password value said in a sentence (4 Dec 2026, third re-check): label + is / hai / : / = / - + value, label +
# value + hai, or value + is / hai + ... + label. Any token of 4+ characters, a plain word too, except these.
_PW_SEP = r"(?:is|was|hai|h(?:e)?|hain|ye\s+hai|yeh\s+hai|=|:|-|–|—|=>)"
_PW_AFTER = re.compile(r"\s*" + _PW_SEP + r"\s*[\"'`]?([^\s\"'`]{4,})", re.I)
# What the password is for may stand between ("the passcode for the locker is 0099", 22 Dec 2026). Not after a bare
# "secret" ("the secret of good tea is patience").
_PW_AFTER_FOR = re.compile(r"\s+(?:for|of|to|on|ka|ke|ki)\s+(?:[^\s.\n]+\s+){0,4}?[^\s.\n:=]+[\s:=]\s*" + _PW_SEP[:-1] +
                           r"|(?<=[:=]))\s*[\"'`]?([^\s\"'`]{4,})", re.I)
_PW_HAI = re.compile(r"\s+([^\s\"'`]{4,})\s+(?:hai|h(?:e)?|hain)(?![\w])", re.I)
_PW_BEFORE = re.compile(r"(?<![\w])([^\s\"'`]{4,})\s+(?:is|hai|h(?:e)?)\s+[^.\n]{0,60}?$", re.I)
_PW_PLAIN_NOT = _PW_NOT_VALUE | {
    "what", "which", "where", "when", "also", "just", "same", "still", "very", "only", "case", "sensitive", "weak",
    "strong", "saved", "stored", "changed", "empty", "blank", "missing", "hidden", "shown", "visible", "correct",
    "right", "nahi", "nahin", "long", "short", "simple", "easy", "hard", "secure", "unsafe", "safe", "needed",
    "optional", "mandatory", "enabled", "disabled", "being", "been", "into", "about", "used", "sent", "given",
    "shared", "written", "printed", "known", "unknown", "their", "they", "them", "then", "than", "always", "never",
    "usually", "often", "same", "slow", "fast", "down", "working", "broken", "locked", "blocked", "different",
    "case-sensitive", "kaise", "kahan", "kyun", "kab", "kuch", "koi", "dena", "batana", "galat", "sahi", "theek",
    "important", "private", "personal", "confidential", "secret", "used", "valid", "over", "done", "gone", "lost",
    "needs", "need", "have", "has", "had", "does", "doesn't", "isn't", "aaya", "gaya", "nahi", "mila", "page",
    "screen", "form", "button", "link", "email", "account", "user", "users", "name", "username"}


def _one_edit(a: str, b: str) -> bool:
    """True when a and b differ by one insert, delete, change, or swap of two neighbouring letters."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                                  and a[diff[1]] == b[diff[0]])
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def _canon_word(word: str) -> str | None:
    w = word.lower()
    for base in (w, w[:-1] if w.endswith("s") else "", w[:-2] if w.endswith("es") else "",
                 re.sub(r"(.)\1+", r"\1", w)):         # doubled letters: "otpp", "passsword"
        if base and base in _SINGLE_LABELS:
            return base
    if len(w) >= 4 and w.isalpha():
        for lab in FUZZY_LABELS:
            if _one_edit(w, lab) or (w.endswith("s") and _one_edit(w[:-1], lab)):
                return lab
    return None


def label_words(text: str) -> str:
    """The text with typo, plural, possessive and capitalised label words written as the label ("Passwrds" ->
    "password", "OTPs" -> "otp", "PW" -> "pw"); every other word is left exactly as it was."""
    def sub(m):
        c = _canon_word(m.group(1))
        return c if c else m.group(0)
    return _LABEL_WORD.sub(sub, text)


def _password_like(text: str) -> bool:
    """A token that looks like a password: 4+ characters with letters and a digit or symbol, mixed case inside one
    word (not an exception name such as KeyError), a quoted or backticked token, or the token right after a colon
    that follows a password label."""
    if _QUOTED.search(text):
        return True
    for tok in text.split():
        t = tok.strip(_EDGE)
        if len(t) < 4:
            continue
        if re.search(r"[^\W\d_]", t) and _PW_SYMBOL.search(t):
            return True
        if re.search(r"[a-z][A-Z]", t) and not _CODE_NAME.match(t):
            return True
    for m in _PW_LABEL_RX.finditer(text):
        after = re.match(r"[^\n:]{0,40}:\s*(\S+)", text[m.end():])
        if after and len(after.group(1).strip(_EDGE)) >= 4:
            return True
    return False


def _plain_value(tok: str) -> bool:
    t = tok.strip(_EDGE)
    return len(t) >= 4 and t.lower() not in _PW_PLAIN_NOT and not _PW_LABEL_RX.fullmatch(t)


def _password_in_sentence(text: str) -> bool:
    """A password label with a value of 4+ characters in a label-and-value shape, even a plain word."""
    for m in _PW_LABEL_RX.finditer(text):
        tail = text[m.end():]
        for rx in (_PW_AFTER, _PW_HAI) + (() if m.group(0).lower() == "secret" else (_PW_AFTER_FOR,)):
            v = rx.match(tail)
            if v and _plain_value(v.group(1)):
                return True
        line_start = max(text.rfind("\n", 0, m.start()), text.rfind(".", 0, m.start() - 1)) + 1
        b = _PW_BEFORE.search(text[line_start:m.start()])
        if b and _plain_value(b.group(1)):
            return True
    return False


def _code_like(text: str, lo: int = 3) -> bool:
    """A run of lo to 8 digits once spaces, dashes and dots between digit groups are taken out (any part of a run);
    a short letter prefix ("G-123456") does not matter."""
    for m in _DIGIT_GROUPS.finditer(text):
        groups = re.findall(r"\d+", m.group(0))
        for i in range(len(groups)):
            total = 0
            for g in groups[i:]:
                total += len(g)
                if lo <= total <= 8:
                    return True
                if total > 8:
                    break
    return False


def _has_code(rest: str, lo: int) -> bool:
    return _code_like(rest, lo) or _code_like(spell_digits(rest.lower(), min_digits=lo), lo)


def secret_by_label(raw: str) -> str | None:
    """Password, one-time code or card security code by co-occurrence of a label and a value (see above)."""
    if not raw:
        return None
    cased = keep_case(raw)
    for v in {label_words(cased), label_words(normalise(raw))}:
        if _PW_LABEL_RX.search(v) and (_password_like(_PW_LABEL_RX.sub(" ", v)) or _password_in_sentence(v)):
            return "a password"
        for rx, why in ((_OTP_LABEL_RX, "a one-time code"), (_CVV_LABEL_RX, "a card security code")):
            if rx.search(v) and _has_code(rx.sub(" ", v), 3):
                return why
        if (_CODE_WORD_RX.search(v) or _TOKEN_RX.search(v)) and _has_code(_TOKEN_RX.sub(" ", v), 4):
            return "a one-time code"
    return None


def _never_leave(raw: str, v: str, skip_phone: bool = True) -> str | None:
    """The never-leave finding in one normalised copy of the text (None = none of those classes). Phone readings of
    a digit run are personal, not never-leave, so they are skipped (the strict gate refuses them by its own rule)."""
    why = _secret_problem(raw, v) or _password_said(v) or secret_by_label(raw) or secret_by_label(v)
    if why:
        return why
    for why, phone in _digit_findings(v):
        if not (skip_phone and phone):
            return why
    if _PIN_SAID.search(v):
        return "a PIN"
    if _OTP_SAID.search(v):
        return "a one-time code"
    if _CVV.search(v):
        return "a card security code"
    if _PAN.search(v):
        return "a PAN-like id"
    if _NINO.search(v):
        return "a national insurance number"
    if _IFSC.search(v):
        return "a bank IFSC code"
    if _NEVER_ID_WORD.search(v) or _GOV_ID.search(v):
        return "an id number"
    if _SSN.search(v):
        return "a social security number"
    if _iban_problem(v):
        return "a bank account number (IBAN)"
    if _seed_phrase(v) or _seed_inline(v):
        return "a wallet recovery phrase"
    if _extreme_spoken(v):
        return "a card, account or id number written in words"
    return None


def never_leave_problem(raw: str) -> str | None:
    """The never-leave finding on every copy both gates read (normalised, joined, unspaced, number words as digits)."""
    if not raw:
        return None
    n = normalise(raw)
    variants = [n]
    for v in (collapse_spaced(n), normalise(unspace(keep_case(raw)))):
        if v not in variants:
            variants.append(v)
    for v in list(variants):
        sv = spell_digits(v)
        if sv not in variants:
            variants.append(sv)
    for v in variants:
        why = _never_leave(raw, v)
        if why:
            return why
    return None


# --------------------------------------------------------------------------- still sensitive under "loose"
#
# 4 Dec 2026: personal data may go, sensitive data may not. Reading chosen on 4 Dec 2026
# (conservative, his to change): health and money (salary, balances, holdings, amounts tied to him) are SENSITIVE and
# stay on the PC under "loose"; phone numbers, email addresses, postal addresses and names are PERSONAL and may go.
# Change the reading here, in this one constant: remove "health" or "money" to let that kind go under "loose".
LOOSE_STILL_SENSITIVE = frozenset({"health", "money"})

_HEALTH_WEAK = {"mg", "bp", "period", "periods", "operation", "ill", "sick", "stress", "stressed", "dose", "result",
                "therapy", "admitted", "crying", "cried", "lonely"}
_PERSON_REF = re.compile(r"(?<![\w'])(?:s?h(?:e|im|is)|they|them|her|their|someone|somebody|patient|" + _ROLE[3:-1] +
                         r")(?![\w'])")
_NAMED_PERSON = re.compile(r"(?<![.!?:\n]\s)(?<![.!?:\n])(?<=\s)([A-Z][a-z]{2,20})(?![\w'])")
_DOSE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s?mg(?![\w])")
_MONEY_LIFE = re.compile(
    r"(?<![\w'])(?:salary|salaries|stipend|pension|income|earn|earns|earned|earning|earnings|ctc|lpa|emi|loan|loans|"
    r"debt|owe|owes|owed|borrowed|lent|savings|fd|net\s+worth|credit\s+score|cibil|bonus|increment|hike|rent|tax|"
    r"taxes|itr|balance|holdings?|portfolio|shares|stocks|demat|mutual\s+funds?|sip|investments?|invested|"
    r"bank\s+statement|credit\s+card\s+bill|kamai|kamaata|kamati|tankhwah|udhaar|udhar|karza|karz)(?![\w'])")
_AMOUNT_ANY = re.compile(r"(?<![\w])\d[\d,]*(?:\.\d+)?(?![\w])")


def _person_named(raw: str, v: str) -> bool:
    if _PRONOUN_DATA.search(v) or _FIRST_PERSON.search(v) or _RELATION.search(v) or _PERSON_REF.search(v) or \
            _DEVA_PRONOUN.search(v) or _DEVA_RELATION.search(v):
        return True
    return any(_unknown(m.group(1)) for m in _NAMED_PERSON.finditer(keep_case(raw)))


def sensitive_kind(raw: str, v: str, privacy_kinds=frozenset(), money: bool = True) -> str | None:
    """Health or money details (whichever LOOSE_STILL_SENSITIVE holds), read with the strict gate's own patterns.
    money False (privacy "open" only, 4 Dec 2026): amounts of money are not read here at all; card, bank, account
    and id numbers are still refused by the never-leave detectors, which do not depend on this."""
    if "health" in LOOSE_STILL_SENSITIVE:
        if "health" in privacy_kinds or _HEALTH_STATEMENT.search(v) or _DOSE.search(v) or \
                (_DEVA_HEALTH.search(v) and _DEVA.search(v)):
            return "health details"
        words = {m.group(0) for m in _HEALTH.finditer(v)} - _HEALTH_WEAK
        if words and _person_named(raw, v):
            return "health details"
    if money and "money" in LOOSE_STILL_SENSITIVE:
        if "money" in privacy_kinds or _MONEY_WORD_AMOUNT.search(v):
            return "money details"
        amount = _MONEY.search(v) or _MONEY_INTL.search(v) or _AMOUNT_K.search(v)
        if _MONEY_LIFE.search(v) and (amount or _AMOUNT_ANY.search(v)):
            return "money details"
        if amount and _person_named(raw, v):
            return "money details"
    return None


def _extreme_in(raw: str, terms, privacy_scan, open_level: bool = False) -> str | None:
    n = normalise(raw)
    variants = [n]
    for v in (collapse_spaced(n), normalise(unspace(keep_case(raw)))):
        if v not in variants:
            variants.append(v)
    for t in terms or ():
        tt = normalise(str(t)).strip()
        if tt and any(re.search(r"(?<!\w)" + re.escape(tt) + r"(?!\w)", v) or
                      re.search(r"(?<!\w)" + re.escape(tt) + r"(?!\w)", v.replace(" ", "")) for v in variants):
            return "a word from the private terms list"
    still = set()
    if privacy_scan is not None:
        for text in [raw] + variants:
            kinds = {str(f.get("kind")) for f in privacy_scan(text) or [] if isinstance(f, dict)}
            hit = sorted(kinds & EXTREME_KINDS)
            if hit:
                return {"api_key": "an API key or token", "password": "a password", "otp": "a one-time code",
                        "card": "a card number", "bank_account": "a bank account number", "ifsc": "a bank IFSC code",
                        "aadhaar": "an Aadhaar number", "pan": "a PAN number", "passport": "a passport number"}[hit[0]]
            still |= kinds & LOOSE_STILL_SENSITIVE
    # the strict gate's own never-leave detectors, on the same copies (and with number words read as digits)
    why = never_leave_problem(raw)
    if why:
        return why
    for v in variants:
        why = sensitive_kind(raw, v, frozenset(still), money=not open_level)
        if why:
            return why
    for v in variants:
        why = _secret_problem(raw, v) or _extreme_digits(v)
        if why:
            return why
        if _extreme_spoken(v):
            return "a card, account or id number written in words"
        if _CVV.search(v):
            return "a card security code"
        if _PIN_CODE.search(v):
            return "a PIN"
        if _SSN.search(v):
            return "a social security number"
        if _GOV_ID.search(v):
            return "a government id number"
        if _NINO.search(v):
            return "a national insurance number"
        if _iban_problem(v):
            return "a bank account number (IBAN)"
        if _seed_phrase(v) or _seed_inline(v):
            return "a wallet recovery phrase"
    return None


def extreme_problem(raw: str, terms=(), privacy_scan=None, decode_ok: bool = False,
                    open_level: bool = False) -> str | None:
    """Why this text may not leave the PC under the loose rule (None = it may). Only the extreme kinds: passwords,
    API keys and tokens, one-time codes and PINs, card numbers and security codes, bank account numbers (IBAN too),
    government id numbers (Aadhaar, PAN, passport, voter id, driving licence, SSN, national insurance), wallet
    recovery phrases, and the owner's own private terms. Read on the same normalised, joined and decoded copies as
    the strict gate (base64, hex, URL-encoded, rot13 and reversed text are decoded once).
    open_level True is privacy "open" (4 Dec 2026): the same, except that amounts of money are not refused (so
    first-person or family wording next to an amount no longer refuses either). Health stays refused."""
    if not raw:
        return None
    why = _extreme_in(raw, terms, privacy_scan, open_level)
    if why:
        return why
    n = normalise(raw)
    hidden = _decoded_variants(raw, n, decode_ok)
    if _ROT13_HINT.search(n) or _looks_rot13(n):
        hidden.append(codecs.encode(raw, "rot13"))
    if _REVERSE_HINT.search(n):
        hidden.append(raw[::-1])
        hidden.append(" ".join(w[::-1] for w in raw.split()))
    for h in hidden:
        why = _extreme_in(h, terms, privacy_scan, open_level)
        if why:
            return why + " (inside encoded or reversed text)"
    return _high_entropy(raw, decode_ok)
