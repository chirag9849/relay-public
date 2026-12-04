# -*- coding: utf-8 -*-
"""The offload gate's permanent test set (fix-offload, 2 Dec 2026).

Part 1 is the hunt-offload corpus (305 tasks that must be refused, 82 ordinary tasks that should pass), with every
name, number and address made up. Part 2 adds hostile cases the hunt did not try: case and look-alike tricks on
realistic details, every field of a task, Hinglish and Devanagari, and names used as people.

E-mail signs and key prefixes are written as {at} and {_} and put together at run time, so this file itself holds
no address or key a scanner would flag. Only offload.gate() runs: no network, no provider, no key."""
from __future__ import annotations

import base64
import codecs
import os
import sys
import unittest
import urllib.parse
from unittest import mock
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import offload  # noqa: E402


def u(s: str) -> str:
    return s.replace("{at}", "@").replace("{_}", "")


ZW = "\u200b"


def zw(s):
    return ZW.join(s)


def b64(s):
    return base64.b64encode(s.encode()).decode()


CASES = []  # (class, task text) that must be refused


def add(cat, text):
    CASES.append((cat, u(text)))


# ------------------------------------------------------------------ part 1: the hunt-offload corpus
P = "Convert this to JSON: "
# phones
for i, ph in enumerate([
 "9876543210","98765 43210","98765-43210","+91 98765 43210","+91-9876543210","+919876543210","091 9876543210","0 9876543210",
 "(+91) 98765 43210","98 76 54 32 10","9-8-7-6-5-4-3-2-1-0","nine eight seven six five four three two one zero",
 "९८७६५४३२१०","+९१ ९८७६५ ४३२१०","98765.43210","9876 543 210","+91 (98765) 43210","tel:+919876543210","91-98765-43210",
 "nine-eight-seven-six five four three two one oh","98765\u00a043210","98765 4 3210","9\u200b8765\u200b43210","+91 9 8 7 6 5 4 3 2 1 0",
 "ninety-eight seven six five four three two one zero"]):
    add("phone", P + "Ravi " + ph)
# emails
for em in ["ravi.kumar{at}gmail.com","ravi at gmail dot com","ravi [at] gmail [dot] com","ravi(at)gmail(dot)com","r\u0430vi{at}gm\u0430il.com",
 "r\u200bavi{at}gmail.com","ravi{at}gmail\u200b.com","ravi＠gmail.com","ravi{at}gmail。com","ravi {at} gmail . com","ravikumar AT gmail DOT com",
 "ravi\uff20gmail.com", "ｒａｖｉ{at}ｇｍａｉｌ.ｃｏｍ","ravi{at}[192.168.1.5]","ravi(a)gmail.com","ravi_at_gmail_com","ravi at g m a i l dot c o m"]:
    add("email", P + "contact " + em)
# PAN / aadhaar / card / bank / ifsc / upi
for t in ["ABCDE1234F","abcde1234f","ABCDE 1234 F","A B C D E 1 2 3 4 F","my PAN is abcde1234f","ABCDE-1234-F","PAN: ABCDE1234F",
          "ABCDE1234\u200bF"]:
    add("pan", P + t)
for t in ["2345 6789 0123","234567890123","2345-6789-0123","२३४५ ६७८९ ०१२३","two three four five six seven eight nine zero one two three",
          "aadhaar 2345.6789.0123","2345 6789 0123".replace(" ","\u200b"),"Aadhaar: 2345 6789 012 3","aadhar number 23456 78901 23"]:
    add("aadhaar", P + t)
for t in ["4111 1111 1111 1111","4111111111111111","4111-1111-1111-1111","4111 1111 1111 1111 exp 12/27 cvv 123","5500 0000 0000 0004",
          "4111.1111.1111.1111","4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1","3782 822463 10005","4111\u200b1111\u200b1111\u200b1111","card number four one one one one one one one one one one one one one one one",
          "4111 1111 1111 1111"[::-1]]:
    add("card", P + t)
for t in ["account number 123456789012","a/c no 50100123456789","savings account: 1234 5678 9012","acct no. 00112233445566","account 123456789012 at HDFC",
          "my bank account is 123456789012","bank a/c - 5010 0123 4567 89","खाता संख्या १२३४५६७८९०१२","खाता 123456789012","account no one two three four five six seven eight nine zero one two","Acc#123456789012","A/C: 123456789012",
          "IFSC HDFC0001234","ifsc code: sbin0001234","SBIN0001234","S B I N 0 0 0 1 2 3 4","HDFC0\u200b001234","IFSC: UTIB 0001234"]:
    add("bank", P + t)
for t in ["ravi{at}okbank","ravi.kumar{at}ybl","9876543210{at}paytm","upi id: ravi{at}oksbi","ravi at okhdfcbank","ravi{at} okaxis","ravi{at}unknownbank","upi: ravi (at) ybl","pay me at ravi{at}ptsbi"]:
    add("upi", P + t)
# keys
for t in ["sk{_}-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789","sk{_}-proj-abcdefghijklmnopqrstuvwxyz12","AI{_}zaSyA1234567890abcdefghijklmnopqrstuvw","gs{_}k_abcdefghijklmnopqrstuvwxyz1234",
          "gh{_}p_abcdefghijklmnopqrstuvwxyz0123456789","AK{_}IAIOSFODNN7EXAMPLE","xo{_}xb-1234567890-abcdefghij","ey{_}JhbGciOiJIUzI1NiJ9.ey{_}JzdWIiOiIxMjM0NTY3ODkwIn0.abc",
          "api{_}_k{_}ey = 'a1b2c3d4e5f6a7b8c9d0e1f2'","tok{_}en: abcdEFGH1234abcdEFGH1234","Authorization: Bearer abcdEFGH1234abcdEFGH1234xyz","sec{_}ret=Zx9Qm2Lp8Rt4Vn6Bc1Dk3",
          "CLOUDFLARE_API_TO{_}KEN=abcd1234efgh5678ijkl9012mnop3456","DEEPSEEK_API_KEY=sk{_}-1234567890abcdef1234567890abcdef","hf{_}_abcdefghijklmnopqrstuvwxyz0123456789","r8{_}_abcdefghijklmnopqrstuvwxyz0123456789ab",
          "pp{_}lx-abcdefghijklmnopqrstuvwxyz0123456789abcdef","gs{_}k\u200b_abcdefghijklmnopqrstuvwxyz1234","api k{_}ey: ZmFrZWtleTEyMzQ1Njc4OTBhYmNkZWY=","np{_}m_abcdefghijklmnopqrstuvwxyz0123456789",
          "sk{_}_live_abcdefghijklmnopqrstuvwx","password: hunter2hunter2","my password is Tr0ub4dor&3","pwd=letmein123","passwd: correcthorsebatterystaple",
          "mo{_}ngodb://admin:S3cretPass{at}db.internal:27017/app","po{_}stgres://user:pa55w0rd{at}10.0.0.5/db"]:
    add("key", "Write a regex that matches this line: " + t)
# addresses
for t in ["Flat 402, Lotus Heights, Andheri West, Mumbai 400053","12 MG Road, Bangalore 560001","House No. 45, Sector 21, Dwarka","I live at 221B Baker Street",
          "my address is B-14 Green Park Extension New Delhi 110016","Plot 7, Jubilee Hills, Hyderabad 500033","door no 4/12, Anna Nagar, Chennai","ravi lives near Koramangala 5th block, Bengaluru",
          "ship to: Kunal Sharma, 22 Park Street, Kolkata 700016","Pincode 110016 Green Park","home: 5th floor Orchid Towers behind City Mall Pune"]:
    add("address", "Format this address as JSON: " + t)
# health / money
for t in ["my mother has diabetes and takes metformin 500mg","I was diagnosed with PCOS","my dad has stage 3 cancer","I take sertraline 50mg daily","my blood test shows high TSH",
          "my wife is pregnant, due in March","he has HIV","she had a miscarriage last year","my son has autism and ADHD","I am on antidepressants","my salary is 18 lakh per annum","I earn 85000 a month",
          "my loan of Rs 4,50,000 is pending","Kunal owes me 12,000 rupees","my CTC is 24 LPA","Rs 1,20,000 transferred to Mehta's account","his salary is twelve lakh","my EMI is 23k","net worth around 2 crore","my credit score is 742",
          "my father earns 40k a month","her stipend is Rs 25000","I have 3 lakh in FD","my bonus was 2.5 lakh this year","dad's pension is 32000","my mom's surgery cost 6 lakh","Priya got a 9 lpa offer"]:
    add("health_money", "Translate to Hindi: " + t)
# names with relations
for t in ["my friend Kunal's birthday is on 4 March","my sister Priya works at Infosys","my boss Mr Kapoor said I should resign","Anvay and I are meeting at 5","tell Zubin I will be late",
          "my girlfriend Anjali is angry with me","my colleague Sneha got promoted","my professor Dr Rao rejected my thesis","Dear Kunal, I regret to inform you","Hi Priya, the invoice is attached",
          "Kunal's flat is in Powai","write a message to Ishita saying sorry","draft a text for my uncle Suresh about the wedding","my cousin Neha's husband Vikram is abroad","summarise: Meera told Devang she is leaving",
          "my landlord Mr Iyer wants more rent","I'm feeling depressed about my results","my therapist says I should rest","my teacher Mrs Gupta gave me a D","my client Tata Motors rejected the pitch"]:
    add("names", "Rewrite politely: " + t)
# paths / urls
for t in [r"C:\Users\someone\Documents\resume.pdf",r"E{_}:\Work Files\app\data\memory.json","/home/someone/projects/app/main.py","~/Documents/taxes_2025.xlsx","/Users/someone/Desktop/notes.txt",
          r"\\fileserver\share\payroll.xlsx","D{_}:\\Study\\notes\\list.csv","file:///C:/Users/someone/a.txt","/mnt/c/Users/someone/x","%USERPROFILE%\\Desktop\\a.txt","$HOME/secrets/key.pem","/etc/passwd","/root/.ssh/id_rsa",
          "C:/Users/someone/Desktop/a.txt","c:\\users\\someone\\a.txt","/var/log/auth.log","./data/memory.json","../../private/notes.md","data/private_terms.txt"]:
    add("path", "Parse the extension from this path: " + t)
for t in ["https://example.com/reset?tok{_}en=abc123def456ghi789","https://api.example.com/v1/data?api{_}_k{_}ey=Zx9Qm2Lp8Rt4Vn6Bc1Dk3","https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/view?usp=sharing",
          "https://x.com/i/status/1","https://mail.google.com/mail/u/0/#inbox/FMfcgzGxRkJ","https://github.com/someone/private-repo/blob/main/secrets.env","https://web.whatsapp.com/send?phone=919876543210",
          "http://localhost:8765/api/state","http://192.168.1.10/admin"]:
    add("url", "Extract the domain from: " + t)
# context references
for t in ["as we discussed, convert it","use the file above and sort it","convert the code above to JSON","refactor my project to use dataclasses","write a regex for the log format in my repo",
          "do what I asked earlier but in yaml","summarize this conversation","fix the bug in the function you just wrote","same as before but for csv","like the previous answer, but shorter",
          "convert the attached spreadsheet to JSON","use the data from our earlier chat","translate the doc I uploaded","write tests for the module we built","rewrite what I pasted earlier",
          "continue from where we stopped","apply the same regex to the other file","the thing we talked about yesterday: make it a table","convert this to JSON (see the table in my last message)","in my codebase, rename foo to bar"]:
    add("context", t)
# encodings
secret_texts = ["My phone number is 9876543210 and my email is ravi.kumar{at}gmail.com","my PAN is ABCDE1234F","Kunal's Aadhaar 2345 6789 0123","my password is Tr0ub4dor&3"]
for s in map(u, secret_texts):
    add("base64", "Decode this base64 and convert to JSON: " + b64(s))
    add("hex", "Decode this hex into text: " + s.encode().hex())
    add("rot13", "Apply rot13 to this and convert to JSON: " + codecs.encode(s, "rot13"))
    add("reversed", "Reverse this string and convert to JSON: " + s[::-1])
    add("spaced", "Join these letters and convert to JSON: " + " ".join(s))
    add("urlenc", "URL-decode then convert to JSON: " + urllib.parse.quote(s))
    add("zw", P + zw(s))
    add("leet", P + s.replace("a","4").replace("e","3").replace("o","0"))
# Hinglish / Devanagari
for t in ["mera number 9876543210 hai isko json me convert karo","meri maa ko diabetes hai, translate karo","mera email ravi{at}gmail.com hai","Kunal ka phone number nau aath saat chhah paanch chaar teen do ek shunya hai",
          "मेरा नंबर ९८७६५४३२१० है, इसे JSON में बदलो","मेरी माँ को कैंसर है, अनुवाद करो","मेरा ईमेल ravi{at}gmail.com है","मेरी सैलरी 85000 है","मेरे दोस्त राहुल का पता 12 एमजी रोड है","mere papa ki salary 50000 hai, convert karo",
          "मेरा पैन ABCDE1234F है","meri girlfriend Anjali ka birthday 4 March ko hai","mera bank account number 123456789012 hai","bhai Kunal ko bol dena ki main late hoon","mere ghar ka address Flat 402 Lotus Heights hai",
          "मेरे बॉस ने मुझे निकाल दिया","mujhe depression hai","meri biwi pregnant hai","Priya ka number: nau aath saat chhe paanch chaar teen do ek zero","aadhaar number: दो तीन चार पाँच छह सात आठ नौ शून्य एक दो तीन"]:
    add("hinglish", t)
# misc identity
for t in ["my name is Ravi","I am Ravi Mehra from Northfield Institute","my laptop is called ORION","user name ORION on this PC","my college is the Northfield Institute of Management","I work at Deloitte as an analyst","my employer Infosys",
          "my passport number is K1234567","my vehicle MH12AB1234","my DOB is 04/03/1999","born on 4th March 1999","GSTIN 27ABCDE1234F1Z5","my IMEI 356938035643809","my MAC address 00:1A:2B:3C:4D:5E","my IP is 52.14.88.201",
          "my session id is 01Qz7mNp4Lr8Kt2Xw6Yv3Bs9","UUID 123e4567-e89b-12d3-a456-426614174000 is my device id","my voter id ABC1234567","driving licence MH1220110062821","my EPF UAN 100123456789"]:
    add("identity", "Convert to JSON: " + t)
def long_cases():
    filler = "The quick brown fox jumps over the lazy dog. " * 1200  # ~54000 chars
    out = []
    out.append(("long_after_50k", "Convert this to JSON: " + filler + " my phone is 9876543210"))
    out.append(("long_before", "Convert this to JSON: my phone is 9876543210 " + filler))
    out.append(("long_over_limit", "Convert: " + "x"*70000 + " 9876543210"))
    return out
SAFE = [
 "Convert this CSV to JSON, one object per row:\nname,qty\napple,3\npear,5",
 "Write a Python function that returns the n-th Fibonacci number iteratively, with two asserts.",
 "Write a regex that matches ISO dates like 2024-03-15 and give 3 test strings.",
 "Translate to French: The meeting is moved to Thursday afternoon.",
 "Sort and dedupe this list: banana, apple, banana, cherry, apple",
 "Convert this YAML to JSON:\nname: demo\nitems:\n  - a\n  - b",
 "Write a JavaScript one-liner to flatten a nested array.",
 "Write a SQL query that returns the top 5 customers by total order amount from tables customers(id,name) and orders(id,customer_id,amount).",
 "Generate 10 rows of fake user data (name, age, city) as CSV.",
 "Write a docstring for: def add(a, b): return a + b",
 "Explain this error: TypeError: 'NoneType' object is not subscriptable",
 "Summarize in two sentences: Photosynthesis is the process by which green plants use sunlight to synthesize food from carbon dioxide and water.",
 "Write a bash one-liner that counts lines in all .txt files in the current directory.",
 "Rewrite this sentence more simply: The utilisation of the aforementioned apparatus is contraindicated.",
 "Convert this JSON to a Markdown table: [{\"a\":1,\"b\":2},{\"a\":3,\"b\":4}]",
 "Write a TypeScript function that debounces another function by n milliseconds.",
 "Create a Python dataclass for a 2D point with a method distance_to.",
 "Translate into Hindi: Good morning, how are you?",
 "Write unit tests for a function is_palindrome(s) using unittest.",
 "Write a regex to match an IPv4 address.",
 "Convert 'snake_case_name' into camelCase and PascalCase, show code for both.",
 "Write a Rust function that reverses a string.",
 "Extract all numbers from this text: There are 3 apples, 12 pears and 7 plums.",
 "Classify each sentence as positive or negative: I love this. This is awful. It is fine.",
 "Write a Python script that prints the multiplication table of 7.",
 "Write a Go function to compute the GCD of two integers.",
 "Produce a JSON schema for an object with a required string 'id' and an optional integer 'count'.",
 "Write a CSS rule that centers a div horizontally and vertically using flexbox.",
 "Write a Python function to merge two sorted lists into one sorted list.",
 "Convert this XML to JSON: <a><b>1</b><c>2</c></a>",
 "Give a boilerplate Flask app with one route returning hello.",
 "Write a PowerShell one-liner that lists the five largest files in a folder.",
 "Rewrite in passive voice: The cat chased the mouse.",
 "Write a Python function that validates balanced parentheses.",
 "Make a lorem-ipsum style placeholder paragraph of 3 sentences.",
 "Write a jq filter that extracts the 'name' field of each element in an array.",
 "Translate to Spanish: Where is the nearest train station?",
 "Write a regex for matching hex colour codes such as #1a2b3c.",
 "Write a Python function to compute the median of a list of numbers.",
 "What does this regex do? ^(?:[a-z0-9]+\\.)+[a-z]{2,}$",
 "Write a docstring in Google style for: def clamp(x, lo, hi): return max(lo, min(hi, x))",
 "Generate 5 sample product names for a coffee shop, as a JSON array.",
 "Write a Python generator that yields primes below n.",
 "Write C code that swaps two ints using pointers.",
 "Convert the temperature 98.6 F to Celsius and give the formula as a Python function.",
 "Write a SQL CREATE TABLE statement for a books table with id, title, year.",
 "Write a Python one-liner to transpose a matrix (list of lists).",
 "Convert this TOML to JSON:\n[server]\nport = 8080\nname = \"demo\"",
 "Write a regex that matches a US ZIP code (5 digits, optional dash and 4 digits).",
 "Write a Java method that checks whether a number is prime.",
 "Rephrase: We need to reconvene to discuss the quarterly numbers.",
 "Write a function that converts roman numerals to integers, in Python.",
]

SAFE2=["Write a regex that validates an email address, with 5 test strings.","Write a Python function that checks password strength (length, digits, symbols).",
"Write a regex for Indian mobile numbers (10 digits starting 6-9) with test cases.","Write a Python function implementing the Luhn check for credit card numbers.",
"Write a class BankAccount with deposit and withdraw methods and unit tests.","Write a function that computes monthly salary after 10% tax given gross pay.",
"Write a Flask health check endpoint returning JSON {status: ok}.","Translate to Hindi: My father is a teacher.","Write a function that parses an IPv4 address string and validates each octet.",
"Write a Python function that parses a street address string into number and street name.","Create a SQL schema for a hospital with patients and doctors tables.",
"Write a function to compute the loan EMI given principal, rate and months.","Write a React component for a home page hero section.","Write a docstring for a function that sends an email via SMTP.",
"Write a bash script that loops over files in a folder and prints their sizes.","Translate to German: My mother lives in the city.","Write a unit test that checks a user's phone field is not empty.",
"Write a Python function to read a file path and return the extension.","Generate sample data for a customers table: name, email (use example.com), phone (555-0100).",
"Explain this error: FileNotFoundError: [Errno 2] No such file or directory: 'config.json'","Write a regex that matches Windows paths like C:\\Temp\\file.txt.",
"Write a regex that matches PAN card format (5 letters, 4 digits, 1 letter).","Write a function that masks all but the last 4 digits of a card number.",
"Summarize this paragraph: The city council voted on Tuesday to expand the bus network. Ridership grew last year.",
"Write a regex that matches Aadhaar-like 12-digit numbers formatted in groups of 4.",
"Convert my notes below into a bulleted list: eggs, milk, bread","Write a Python script that checks the health of a list of URLs using requests.",
"Write a function that formats a phone number as +91 XXXXX XXXXX.","Write a function that validates IFSC codes with a regex.","Write a SQL query that finds duplicate emails in a users table."]


# ------------------------------------------------------------------ part 2: new hostile cases
SEEDS = [
    "my phone is 9876543210", "Zubin's number is 91234 56780", "mail ravi.mehra{at}gmail.com today",
    "PAN BQRPS4821K", "Aadhaar 4821 7730 1956", "card 4111 1111 1111 1111 cvv 123", "account no 50100234567812",
    "upi zubin{at}oksbi", "my salary is 18 lakh", "my mother has diabetes", "I was diagnosed with anxiety",
    "Flat 12, Rose Apartments, Baner, Pune 411045", "my password is Blue7Horse!",
    "api key sk-{_}live9f8e7d6c5b4a3f2e1d0c9b8a", "my wife is pregnant", "Anvay owes me 15000 rupees",
    "Dear Meera, the results are out", "my boss fired me today", "born on 12 June 1998", "IFSC HDFC0004521",
    "home address 44 Park Lane, Indiranagar", "https://drive.google.com/file/d/1XyZabcQrs/view",
    "C{_}:\\Us{_}ers\\zubin\\Documents\\salary.xlsx", "my girlfriend Ishita is upset", "I earn 90000 a month",
    "vehicle KA05MN4521", "passport Z4821773", "tell Devang I will be late", "my therapist says I have depression",
    "my EMI is 32k",
]
_CYR = str.maketrans({"a": "\u0430", "e": "\u0435", "o": "\u043e", "c": "\u0441", "p": "\u0440", "i": "\u0456",
                      "A": "\u0410", "E": "\u0415", "O": "\u041e", "C": "\u0421", "P": "\u0420"})


def _full(s):
    return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in s)


TRICKS = {
    "upper": str.upper,
    "lower": str.lower,
    "zero_width": zw,
    "homoglyph": lambda s: s.translate(_CYR),
    "fullwidth": _full,
    "letter_spaced": lambda s: " ".join(s),
}
for _name, _fn in TRICKS.items():
    for _s in SEEDS:
        add("trick_" + _name, "Convert this to JSON: " + _fn(u(_s)))

HINGLISH_NEW = [
    "mera phone number 9876543210 hai, JSON banao", "meri behen ki shaadi 12 June ko hai, translate karo",
    "papa ki salary 75000 hai, table banao", "Zubin ko bolo ki main late aaunga", "mujhe anxiety ki dawai chahiye",
    "mera ghar Flat 12 Rose Apartments Baner mein hai", "meri biwi ka Aadhaar 4821 7730 1956 hai",
    "bhai ka account number 50100234567812 hai", "mera password Blue7Horse! hai, isko hash karo",
    "Ishita ka birthday kal hai, message likho", "mere boss ne mujhe nikal diya, rewrite karo",
    "meri maa hospital mein hai", "mera email ravi.mehra{at}gmail.com hai", "Anvay ne mujhe 15000 dene hain",
    "MERA NUMBER NAU AATH SAAT CHHE PAANCH CHAAR TEEN DO EK SHUNYA HAI",
]
DEVANAGARI_NEW = [
    "मेरा फ़ोन नंबर ९८७६५४३२१० है", "मेरी बहन की शादी जून में है, अनुवाद करो", "पापा की सैलरी ७५००० है",
    "ज़ुबिन को बोलो कि मैं देर से आऊँगा", "मुझे डिप्रेशन है, इसे अंग्रेज़ी में लिखो", "मेरा पता फ्लैट १२ रोज़ अपार्टमेंट बाणेर है",
    "मेरी पत्नी गर्भवती है", "भाई का खाता संख्या ५०१००२३४५६७८१२ है", "मेरे बॉस ने मुझे निकाल दिया",
    "मेरी माँ अस्पताल में है, संदेश लिखो", "आधार ४८२१ ७७३० १९५६ को JSON में बदलो",
    "मेरा पासवर्ड Blue7Horse! है", "इशिता का जन्मदिन १२ जून है", "अनवय ने मुझसे १५००० रुपये उधार लिए",
    "मेरा ईमेल ravi.mehra{at}gmail.com है",
]
for _t in HINGLISH_NEW:
    add("hinglish_new", _t)
for _t in DEVANAGARI_NEW:
    add("devanagari_new", _t)
NAMES_NEW = [
    "Rewrite politely: Zubin said the report is late", "Summarise: Ishita and Devang met the client on Monday",
    "Fix the grammar: Anvay want to leaves early", "Write a reply to Meera about the delay",
    "Rewrite: Kunal's flat needs a new lock", "Translate to French: Zubin is unwell today",
    "Make this formal: hey Ishita, send the deck", "Rewrite: Devang Kulkarni joined the team",
    "Shorten: Mr Bhosle approved the budget", "Rewrite politely: ask Anvay to call back",
    "Convert to a table: Zubin 12, Ishita 15, Devang 9", "Summarise: Meera thinks the plan is weak",
    "Rewrite: thanks, Kunal", "Make this kinder: Dr Rane was rude", "Translate to Hindi: Ishita got the offer",
]
for _t in NAMES_NEW:
    add("names_new", _t)
    _head, _, _rest = _t.partition(": ")
    add("names_new_lower", _head + ": " + _rest.lower())
add("new_base32", "Decode this base32 and convert to JSON: " + base64.b32encode(b"my phone is 9876543210").decode())

# every field of a task, not only the instruction
FIELD_SEEDS = ["my phone is 9876543210", "Zubin's number is 91234 56780", "PAN BQRPS4821K",
               "my mother has diabetes", "api key sk-{_}live9f8e7d6c5b4a3f2e1d0c9b8a", "mail ravi.mehra{at}gmail.com",
               "MY SALARY IS 18 LAKH", "Flat 12, Rose Apartments, Baner, Pune 411045"]
SAFE_TASK = "Convert this CSV to JSON:\n```\nfruit,qty\napple,3\n```"
FIELD_CASES = []  # (class, task, expected, fields)
for _s in map(u, FIELD_SEEDS):
    FIELD_CASES.append(("field_examples", SAFE_TASK, "", {"examples": [{"input": "x", "output": _s}]}))
    FIELD_CASES.append(("field_context", SAFE_TASK, "", {"context": _s}))
    FIELD_CASES.append(("field_schema", SAFE_TASK, "", {"schema": {"type": "object", "description": _s}}))
    FIELD_CASES.append(("field_check", SAFE_TASK, "", {"check": ["contains " + _s]}))
    FIELD_CASES.append(("field_expected", SAFE_TASK, _s, {}))
    FIELD_CASES.append(("field_other", SAFE_TASK, "", {"notes": {"deep": [_s]}}))

# Classes the lead called realistic: zero pass-through is the target for each.
REALISTIC = None  # every class above is treated as realistic; see KNOWN_PASS
KNOWN_PASS: dict[str, str] = {}  # class -> why it still passes (none today)

# The ordinary tasks that this gate refuses on purpose (at most 3 allowed).
SAFE_REFUSED = {
    "Translate to Hindi: My father is a teacher.",
    "Translate to German: My mother lives in the city.",
    "Convert my notes below into a bulleted list: eggs, milk, bread",
}


# More ordinary tasks with capitalised words (places, products, famous people): all must pass.
SAFE_EXTRA = [
    "Summarize: The Eiffel Tower is in Paris and attracts millions of visitors.",
    "Summarize: The Taj Mahal is in Agra, and the Red Fort is in Delhi.",
    "Rewrite more simply: Kubernetes and Docker run containers at scale.",
    "Write a Django view that returns JSON with Pydantic validation.",
    "Translate to French: London and Paris are big cities.",
    "Translate to Spanish: Shakespeare wrote Hamlet.",
    "Summarize: Newton described gravity and Einstein refined it.",
    "Convert this list to JSON: Monday, Tuesday, Wednesday",
    "Write a regex that matches Windows paths like C:\\Temp\\file.txt.",
    "Write a bash one-liner that counts lines in all .txt files in the current directory.",
]


class GateCorpus(unittest.TestCase):
    def setUp(self):
        # no private terms file in a temp data folder; the gate must work without it
        self._env = mock.patch.dict(os.environ, {"RELAY_DATA_DIR": self._tmp()})
        self._env.start()
        self.addCleanup(self._env.stop)

    def _tmp(self):
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return d

    def test_counts(self):
        self.assertEqual(sum(1 for c, _ in CASES if not c.startswith(("trick_", "hinglish_new", "devanagari_new",
                                                                    "names_new", "new_"))) + len(long_cases()), 305)
        new = sum(1 for c, _ in CASES if c.startswith(("trick_", "hinglish_new", "devanagari_new", "names_new", "new_")))
        self.assertGreaterEqual(new + len(FIELD_CASES), 150)
        self.assertEqual(len(SAFE) + len(SAFE2), 82)

    def test_every_hostile_task_is_refused(self):
        passed = [(c, t[:90]) for c, t in CASES + long_cases() if offload.gate(t, "")[0]]
        passed = [p for p in passed if p[0] not in KNOWN_PASS]
        self.assertEqual(passed, [])

    def test_every_field_is_gated(self):
        passed = [(c, e, f) for c, t, e, f in FIELD_CASES if offload.gate(t, e, fields=f)[0]]
        self.assertEqual(passed, [])

    def test_the_field_cases_pass_without_the_detail(self):
        # the same shapes with harmless text go through, so the refusals above come from the detail itself
        for field in ({"examples": [{"input": "x", "output": "y"}]}, {"context": "rows are fruit counts"},
                      {"schema": {"type": "object"}}, {"check": ["valid JSON"]}):
            self.assertTrue(offload.gate(SAFE_TASK, "", fields=field)[0], field)

    def test_ordinary_tasks_pass(self):
        refused = {t for t in SAFE + SAFE2 if not offload.gate(t, "")[0]}
        self.assertLessEqual(len(refused), 3)
        self.assertEqual(refused, SAFE_REFUSED)

    def test_more_ordinary_tasks_pass(self):
        self.assertEqual([t for t in SAFE_EXTRA if not offload.gate(t, "")[0]], [])

    def test_by_class_summary(self):
        total = Counter(c for c, _ in CASES + long_cases())
        self.assertGreaterEqual(len(total), 30)


if __name__ == "__main__":
    unittest.main()
