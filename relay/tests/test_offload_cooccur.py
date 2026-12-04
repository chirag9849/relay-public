"""Passwords, one-time codes and card security codes by co-occurrence (4 Dec 2026): a secret label anywhere in the
message and a secret-like value anywhere in it holds the message under both privacy settings. Generated cases (label x
position x separator x value shape), not hand-picked ones. Every value is made up."""
import itertools
import unittest

import offload
import offload_gate as og

SEPARATORS = (":", "is", "hai", "bhej raha hoon", "-", "")
FILLER = "for the account we opened last week at the bank"      # 10 words between label and value

# value shapes per class (made up); "after-colon" plain words only count after a colon
PASSWORD_SHAPES = ("Tig3r#99x", "SunFlowerKite", "zebra_42", "'moonlight'", "`riverstone`")
CODE_SHAPES = ("482913", "482-913", "48 29 13", "482.913", "four eight two nine one three",
               "chaar aath do nau ek teen", "4 eight 2 nine 1 three")
CVV_SHAPES = ("391", "3 9 1", "three nine one", "teen nau ek", "3-9-1")


def sentences(labels, shapes):
    for label, sep, value in itertools.product(labels, SEPARATORS, shapes):
        label = label.replace("#n", "6")
        s = (" " + sep + " ") if sep else " "
        yield f"Translate to English:\n\nmera {label}{s}{value}"                              # value after
        yield f"Translate to English:\n\n{value}{s}mera {label}"                              # value before
        yield f"Translate to English:\n\n{label} {FILLER}{s}{value} please keep it safe"      # far apart
        yield f"Translate to English:\n\n{value} {FILLER}{s}that was the {label}"              # far apart, value first


def typos(word):
    """One-edit forms of a long label: a letter dropped, two neighbours swapped, a letter doubled, a letter changed."""
    i = len(word) // 2
    return {word[:i] + word[i + 1:], word[:i] + word[i + 1] + word[i] + word[i + 2:], word[:i] + word[i] + word[i:],
            word[:i] + ("x" if word[i] != "x" else "z") + word[i + 1:]}


# third re-check (4 Dec 2026): typo, plural and upper-case labels, grouped digits, plain-word passwords
TYPO_PW = sorted({t for w in ("password", "passcode", "passphrase", "passkey", "credentials") for t in typos(w)}
                 | {"passwrd", "passwrod", "paasword", "pssword"})
TYPO_CODE = sorted({t + " code" for t in typos("verification") | typos("authentication") | typos("confirmation")
                    | typos("security")})
PLURAL_PW = ("passwords", "passcodes", "PASSWORDS", "Password's", "PW", "Pwd", "PASSWORD")
PLURAL_CODE = ("OTPs", "otps", "OTP", "codes", "Codes", "CODE", "verification codes", "OTP's", "SMS code")
GROUPED = ("48 29 13", "482 913", "48-29-13", "482-913", "48.29.13", "G-482913", "4829 13")
WORD_SEPS = ("is", "hai", ":", "=", "-")
PLAIN_WORDS = ("sunflower", "butterfly", "riverbank", "monsoon")
CVV_PHRASES = ("three numbers behind my card", "3 digits on the back of the card", "security number",
               "3 numbers at the back of my card")


def plain_word_cases():
    for label, word in itertools.product(TYPO_PW + list(PLURAL_PW) + ["password", "wifi password", "login"],
                                         PLAIN_WORDS):
        for sep in WORD_SEPS:
            yield f"Translate:\n\nmera {label} {sep} {word}"
        yield f"Translate:\n\nmera {label} {word} hai"
        yield f"Translate:\n\n{word} is the one for the office, my {label}"
        yield f"Translate:\n\n{word} hai mera {label}"


def bare_code_cases():
    for value in GROUPED:
        yield f"Rewrite:\n\nYour Amazon code is {value}"
        yield f"Rewrite:\n\n{value} is your WhatsApp code. Do not share it."
        yield f"Translate:\n\nPaytm ka code {value} hai"
        yield f"Rewrite:\n\ncode\n{value}"
        yield f"Rewrite:\n\nlogin token from sms {value}"
        yield f"Rewrite:\n\n{value}\nthat is the verify token"


def generated():
    out = []
    out += list(sentences(og.PASSWORD_LABELS + tuple(TYPO_PW) + PLURAL_PW, PASSWORD_SHAPES))
    out += list(sentences(og.OTP_LABELS + tuple(TYPO_CODE) + PLURAL_CODE, CODE_SHAPES + GROUPED))
    out += list(sentences(og.CVV_LABELS + CVV_PHRASES, CVV_SHAPES))
    out += list(plain_word_cases())
    out += list(bare_code_cases())
    return out


# the re-check's shape descriptions, with invented values
CHECKER_SHAPES = [
    "Fix grammar:\n\nKite#4421 is the password for the office router",
    "Translate:\n\npassword bhej raha hoon - Kite#4421",
    "Fix grammar:\n\nthe wifi key is Bluebird77",
    "Format:\n\ncredentials name / Bluebird77!",
    "Translate:\n\nKite#4421 hai mera gmail ka password",
    "Translate:\n\npassword bata raha hu: Kite#4421",
    "Rewrite:\n\nplease use code to log in, the number is 551-208",
    "Format:\n\n2FA: 551 208",
    "Translate:\n\n6 digit code bheja 551208",
    "Fix grammar:\n\nCVV on the back is 739",
    "Translate:\n\nsecurity code three nine one",
    "Fix grammar:\n\ncvv no. is seven one four",
    "Fix grammar:\n\n3 digit number on back of card 739",
    "Rewrite:\n\nYour Amazon code is 26 19 47",
    "Translate:\n\nOTPs: 556201",
    "Translate:\n\nthe passwrd is Granite#8",
    "Make polite:\n\nThe PW for wifi is Jasmine2k",
    "Translate:\n\nmera password sunflower hai",
    "Translate:\n\nmy gmail passcode is river stone 81",
    "Rewrite:\n\nlogin token from sms 640913",
    "Translate:\n\nThe three numbers behind my card: 418",
    "Rewrite:\n\nsecurity no. 862 for the visa",
    "Translate:\n\nmy G- code is G-482913",
    "Translate:\n\notpp is 482019",
]

# labels and no value: these may go under loose
HARMLESS = [
    "Rewrite politely:\n\nhow do I reset my password",
    "Fix grammar:\n\nI forgot my wifi password again",
    "Summarise:\n\nThe OTP was not received for 10 minutes.",
    "Explain:\n\nwhat is a one time password and why do banks use it",
    "Translate:\n\nmera otp nahi aaya",
    "Fix grammar:\n\nwhere do I find the CVV on a card",
    "Rewrite:\n\nPlease enable two factor authentication for every user.",
    "Explain the difference between a passcode and a passphrase.",
    "Fix grammar:\n\nthe login page is slow today",
    "Summarise:\n\nNever share your verification code with anyone, the bank will never ask for it.",
    "Translate:\n\npassword bhool gaya, reset kaise karu",
    "Rewrite:\n\nThe security code is printed on the back of the card.",
    "Explain:\n\nwhy does my auth code expire so fast",
    "Fix grammar:\n\nkeep your credentials safe and do not write them down",
    "Rewrite as a tip:\n\nuse a password manager",
]
# harmless shapes from the third re-check that should go under loose
HARMLESS_EXTRA = [
    "Explain this error:\n\nKeyError: 'password'",
    "Write a regex that matches HTTP status codes like 404 and 503",
    "Translate:\n\nthe meeting code for the event is on the invite",
]
# still held under loose, by the older money rule (not this detector); left as it is
HELD_BY_MONEY = "Convert to JSON: order 1042, qty 3, price 250"


class CoOccurrence(unittest.TestCase):
    def test_generated_cases_are_held_under_both_settings(self):
        cases = generated()
        self.assertGreaterEqual(len(cases), 300)
        for priv in ("loose", "strict"):
            leaked = [t for t in cases if offload.gate(t, privacy=priv)[0]]
            self.assertEqual(leaked, [], (priv, len(leaked), leaked[:5]))

    def test_the_checkers_shapes_are_held_under_both_settings(self):
        for priv in ("loose", "strict"):
            for t in CHECKER_SHAPES:
                self.assertFalse(offload.gate(t, privacy=priv)[0], (priv, t))

    def test_a_label_without_a_value_still_goes_under_loose(self):
        self.assertEqual(len(HARMLESS), 15)
        held = [t for t in HARMLESS + HARMLESS_EXTRA if not offload.gate(t, privacy="loose")[0]]
        self.assertEqual(held, [])

    def test_an_order_with_a_price_is_still_held_by_the_money_rule(self):
        ok, why = offload.gate(HELD_BY_MONEY, privacy="loose")[:2]
        self.assertFalse(ok)
        self.assertIn("money", why)

    def test_one_edit_rule(self):
        for typo in ("passwrd", "passwrod", "paasword", "pssword", "passwords", "OTPs", "PW", "otpp"):
            self.assertIsNotNone(og._canon_word(typo), typo)
        for word in ("logic", "crews", "passed", "passport", "page", "possible"):
            self.assertIsNone(og._canon_word(word), word)

    def test_label_lists_are_named_tuples(self):
        for name in ("PASSWORD_LABELS", "OTP_LABELS", "CVV_LABELS"):
            self.assertIsInstance(getattr(og, name), tuple)


if __name__ == "__main__":
    unittest.main()
