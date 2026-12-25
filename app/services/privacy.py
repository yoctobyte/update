"""Names and facts in crime and court stories: the editorial rules, and the code check
that a text written by a model follows them. No model calls here (see llm.py)."""
import re

RULES = """Regels voor berichten over misdrijven, politie en rechtszaken:
- Noem GEEN namen, voornamen of initialen van verdachten, veroordeelden, slachtoffers, getuigen of hun familie, ook niet als de bron dat wel doet. Schrijf dus nooit "Voornaam X." of "X.Y.", maar bijvoorbeeld "een 35-jarige man uit Utrecht" of "de verdachte".
- Algemeen bekende personen noem je juist WEL bij naam, ook als verdachte, veroordeelde of slachtoffer: (oud-)politici en bestuurders, topsporters, artiesten, tv-persoonlijkheden, bekende ondernemers en criminelen die landelijk bekend zijn. Maak van hen geen "een ondernemer" of "een oud-wethouder". Nederlandse media korten de achternaam van een onbekende verdachte af; staat een verdachte met volledige naam in de bron, dan is dat een aanwijzing (geen bewijs) dat die bekend is.
- Slachtoffers, getuigen en familie die alleen door dit nieuws bekend zijn, noem je niet, ook niet als de bron hun volledige naam geeft. Mensen van wie de politie zelf de naam verspreidt omdat ze gezocht of vermist worden, mag je noemen.
- Laat gezondheid, beperking, afkomst en geloof van deze mensen weg, tenzij het bericht zonder dat niet te begrijpen is.
- Volg de bron precies: terechtstaan is geen veroordeling, een eis is geen straf, een aanhouding is geen schuld. Schrijf alleen "veroordeeld" als de bron een uitspraak van de rechter meldt.
- Schrijf eerdere feiten niet aan de verdachte toe als de bron dat niet doet."""

_CRIME = re.compile(
    r"\b(verdacht(?:e|en)|veroorde\w+|rechtbank|rechters?|rechtszaa?k\w*|gerechtshof|officier van justitie|"
    r"openbaar ministerie|celstraf\w*|gevangenisstraf\w*|taakstraf\w*|jeugddetentie|aangehouden|opgepakt|arrestatie\w*|"
    r"gearresteerd|terecht(?:staan|staat|stond|zitting)|vrijgesproken|vrijspraak|tbs|slachtoffers?|misbruik\w*|"
    r"mishandel\w*|brandsticht\w*|vermoord\w*|moord\w*|doodslag|steekpartij\w*|doodgestoken|neergestoken|"
    r"verkracht\w*|aanranding\w*|zedenzaak|ontucht|gijzel\w*|femicide)\b", re.I)

# "Danny C. Volgens ...": the capitalised word after the initial starts a sentence.
# "George W. Bush": it is a surname, so this is a full name and no court notation.
_STARTERS = ("Hij Zij Ze Het De Een Volgens Deze Dit Dat Die Ook Maar Toen Tijdens Daarnaast Daarna Er In Op Na Voor "
             "Met Omdat Eerder Zijn Haar Hun Wel Nu Bij Door Naast Verder Vorig Vorige Justitie Politie Zowel Naar Wat "
             "Wie Toch Beide Twee Drie Hierdoor Daarbij Daardoor Daarom Vandaag Sinds Uit Tegen Of Als Onder Binnen "
             "Rechtbank Rechters Slachtoffer Slachtoffers Verdachte Verdachten Advocaat Agenten Familie Nabestaanden "
             "Van Aan Om Over Tot En Hoewel Ondanks Terwijl Wanneer Waar Meer Nog Inmiddels Uiteindelijk Later").split()
_NOT_SURNAME = rf"(?!\s?(?!(?:{'|'.join(_STARTERS)})\b)[A-Z][a-zà-ÿ]+)(?! (?:(?:van|de|den|der|ten|ter) )+[A-Z])(?![A-Z])"
_PREFIX = r"(?:(?:van|de|den|der|el|al|ten|ter) )*"
_NAME_INITIAL = re.compile(rf"\b([A-Z][a-zà-ÿ]+(?:-[A-Z]?[a-zà-ÿ]+)?) ({_PREFIX}[A-Z])\.{_NOT_SURNAME}")
_INITIALS = re.compile(rf"(?<![\w.])([A-Z]\. ?{_PREFIX}[A-Z])\.{_NOT_SURNAME}")
_NOT_A_NAME = {"Vitamine", "Plan", "Hepatitis", "Influenza", "Groep", "Serie", "Type", "Categorie", "Klasse", "Blok",
               "Route", "Optie", "Variant", "Team", "Fase", "Artikel", "Box", "Poule", "Vak", "Gebouw", "Lijst"} | set(_STARTERS)
_STAGE_NAMES = {("Ali", "B")}  # known to everyone by exactly this name
_ABBREVIATIONS = {"B.V", "N.V", "V.S", "V.N", "D.C", "L.A", "T.V", "O.M", "P.C", "A.D"}
# Common words of a verdict; without any of them in the source, "veroordeeld" is invented.
_VERDICT = re.compile(r"veroorde|vonnis|schuldig|opgelegd|\blegt\b|\blegde\b|gestraft|uitgesproken|celstraf voor|(?:jaar|maanden) cel voor|"
                      r"\b(?:krijgt|kreeg|krijgen|kregen)\b[^.]{0,50}\b(?:cel|celstraf|straf|taakstraf|jaar|maanden|tbs)\b|"
                      r"\bmoet(?:en)?\b[^.]{0,50}\bcel in\b", re.I)


def _court_names(text: str) -> list[tuple[str, str]]:
    """(notation, first name) for every "Danny C."; first name is '' for "D.C."."""
    found = [(m.group(0), m.group(1)) for m in _NAME_INITIAL.finditer(text) if m.group(1) not in _NOT_A_NAME
             and (m.group(1), m.group(2)) not in _STAGE_NAMES]
    return found + [(m.group(0), "") for m in _INITIALS.finditer(text)
                    if m.group(1).replace(" ", "") not in _ABBREVIATIONS]


def is_sensitive(source: str, draft: str = "") -> bool:
    """About a crime or court case: gets a second review before it is published."""
    if _CRIME.search(draft):
        return True
    words = {w.lower() for w in _CRIME.findall(source)}
    return len(words) >= 2 or bool(words and _court_names(source))


def problems(source: str, draft: str) -> list[str]:
    """What is wrong with a draft about a sensitive subject; empty = may be published."""
    found = [f'naam of initialen: "{notation}"' for notation, _ in _court_names(draft)]
    for first in sorted({first for _, first in _court_names(source) if first}):
        if re.search(rf"\b{re.escape(first.lower())}\b", source):
            continue  # an ordinary word: a subheading glued to "K. was bang"
        if re.search(rf"(?<!\w){re.escape(first)}s?(?!\w)", draft):
            found.append(f'voornaam: "{first}"')
    # Not "veroordeelt de aanval" (condemns).
    if re.search(r"\bveroordeeld(e|en)?\b(?= (?:tot|voor|wegens|om|na|man|vrouw)\b)", draft, re.I) and not _VERDICT.search(source):
        found.append('"veroordeeld", maar de bron meldt geen uitspraak')
    return list(dict.fromkeys(found))
