from bs4 import BeautifulSoup
import html
import html as html_lib
import json
import os
import re
import shutil
import unicodedata

# Interrupteurs de variante de site, tous a comportement par defaut identique
# au site d'origine (Ariinui.github.io) - voir le mirroir "Etude"
# (tematauira.github.io, sa propre organisation/domaine racine, sans cameos
# ni tahitien) qui les surcharge via variables d'environnement au build.
# SITE_BASE reste utile si un futur mirroir etait servi sous un sous-chemin.
_site_base_raw = os.environ.get('SITE_BASE', '').strip('/')
# Accepte la valeur avec ou sans slash de tete (ex. 'tematauira.github.io')
# - certains shells (Git Bash/MSYS sous Windows) reecrivent silencieusement
# une valeur d'env commencant par '/' en chemin Windows local.
SITE_BASE = f'/{_site_base_raw}' if _site_base_raw else ''
SITE_NAME = os.environ.get('SITE_NAME', 'Etude')
SITE_CAMEOS = os.environ.get('SITE_CAMEOS', '1') == '1'
SITE_CONFERENCE_ANALOGIES = os.environ.get('SITE_CONFERENCE_ANALOGIES', '1') == '1'
SITE_TAHITIEN = os.environ.get('SITE_TAHITIEN', '1') == '1'
SITE_CACHE = os.environ.get('SITE_CACHE', 'bam')
# "Continuer" compact ('Livre C:V') au lieu de 'Volume : Livre Chapitre C,
# verset V'. Si le site garde francais ET tahitien (SITE_TAHITIEN), un
# prefixe FR/TAH est ajoute devant la reference pour lever l'ambiguite
# entre les 2 lignes "Continuer" possibles sur l'accueil.
SITE_COMPACT_CONTINUE = os.environ.get('SITE_COMPACT_CONTINUE', '1') == '1'

VERSE_REF_RE = re.compile(r'(\d+)\s*:\s*(\d+)(?:\s*-\s*(\d+))?')

SUPERSCRIPT_DIGITS = str.maketrans('0123456789', '⁰¹²³⁴⁵⁶⁷⁸⁹')


def to_superscript(n):
    return str(n).translate(SUPERSCRIPT_DIGITS)


# ---------------------------------------------------------------------------
# Volume 1 source : Livre de Mormon tahitien/francais (livre_de_mormon.html)
# ---------------------------------------------------------------------------

def parse_bom_source(path):
    with open(path, 'r', encoding='utf-8') as file:
        soup = BeautifulSoup(file, 'lxml')

    chapters = soup.find_all('h1', id=re.compile(r'chapitre-\d+'))
    book_data = []
    current_book = None
    chapter_list = []
    # Dans la source, le resume d'un chapitre est place juste AVANT son propre
    # <h1> (comme sur le site officiel) - la fenetre de scan d'un chapitre
    # (de son h1 au h1 suivant) capture donc en realite le resume du chapitre
    # SUIVANT. pending_introduction reporte ce resume trouve a l'iteration
    # precedente vers le chapitre courant, plutot que de l'assigner au
    # chapitre qui vient de le contenir dans sa fenetre de scan.
    pending_introduction = None

    for chapter in chapters:
        chapter_title = chapter.text.strip()
        book_name = ' '.join(chapter_title.split()[:-2])  # retire "Chapitre X"
        if book_name != current_book:
            if current_book is not None:
                book_data.append({'book_title': current_book, 'chapters': chapter_list})
            current_book = book_name
            chapter_list = []

        verses = []
        introduction_for_next = None
        next_element = chapter.find_next()
        while next_element and (next_element.name != 'h1' or not next_element.get('id', '').startswith('chapitre-')):
            if next_element.name == 'div' and 'verse-container' in next_element.get('class', []):
                tahitien = next_element.find('div', class_='tahitien')
                francais = next_element.find('div', class_='francais')
                verse_text = {
                    'tahitien': tahitien.text.strip() if tahitien else '',
                    'francais': francais.text.strip() if francais else ''
                }
                if 'introduction' in next_element.get('class', []):
                    introduction_for_next = verse_text
                else:
                    verses.append(verse_text)
            next_element = next_element.find_next()

        chapter_list.append({
            'title': chapter_title,
            'verses': verses,
            'introduction': pending_introduction
        })
        pending_introduction = introduction_for_next

    if current_book and chapter_list:
        book_data.append({'book_title': current_book, 'chapters': chapter_list})

    return book_data


def split_verse_number(francais_text):
    """Renvoie (numero_de_verset, texte_sans_le_numero) ou (None, texte) si pas de numero en tete."""
    m = re.match(r'^(\d+)\s+(.*)$', francais_text, re.DOTALL)
    if m:
        return int(m.group(1)), m.group(2)
    return None, francais_text


# ---------------------------------------------------------------------------
# Glossaire tahitien au tap (tah_dict.json, extrait une fois pour toutes du
# dictionnaire REO via build_tah_dict.py - pas une dependance de generation,
# juste un fichier de donnees commite comme livre_de_mormon.html)
# ---------------------------------------------------------------------------

TAH_MACRON_MAP = str.maketrans('āēīōūĀĒĪŌŪ', 'aeiouAEIOU')
TAH_OKINA_RE = re.compile(r"[‘’ʻ\x27]")
TAH_WORD_RE = re.compile(r"[A-Za-zĀĒĪŌŪāēīōū][A-Za-zĀĒĪŌŪāēīōū‘’ʻ\x27]*")

try:
    with open('tah_dict.json', 'r', encoding='utf-8') as f:
        tah_dict = json.load(f)
except FileNotFoundError:
    tah_dict = {}


def tah_normalize(word):
    word = word.translate(TAH_MACRON_MAP)
    word = TAH_OKINA_RE.sub('', word)
    return word.lower()


MAX_PHRASE_WORDS = 5

FR_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+")
GLOSS_CAT_RE = re.compile(r'^[a-zàâäéèêëïîôöùûüç]{1,6}:\s*(.*)$', re.IGNORECASE)

# Mots-outils francais (articles, pronoms, prepositions, conjonctions...)
# exclus des mots de glose consideres pour la correspondance - sans ca, un
# sens comme "art: le, la, les, un, des," matche PRESQUE TOUJOURS (ces mots
# apparaissent dans quasiment chaque verset), rendant la desambiguisation
# inutile pour les mots grammaticaux tahitiens (ex. "te"). Seuls des mots de
# contenu (verbes, noms, adjectifs specifiques) doivent pouvoir declencher
# une correspondance.
FR_STOPWORDS = {
    'le', 'la', 'les', 'un', 'une', 'des', 'du', 'de', 'et', 'ou', 'où', 'a', 'à',
    'au', 'aux', 'en', 'que', 'qui', 'quoi', 'dont', 'ce', 'cet', 'cette', 'ces',
    'se', "s'", 'sa', 'son', 'ses', 'leur', 'leurs', 'mon', 'ma', 'mes', 'ton', 'ta',
    'tes', 'notre', 'nos', 'votre', 'vos', 'il', 'elle', 'ils', 'elles', 'on', 'nous',
    'vous', 'je', "j'", 'tu', 'me', "m'", 'moi', 'toi', 'te', "t'", 'lui', 'eux', 'y',
    'ne', 'pas', 'plus', 'moins', 'mais', 'donc', 'car', 'ni', 'si', 'dans', 'sur',
    'sous', 'pour', 'par', 'avec', 'sans', 'vers', 'chez', 'entre', 'être', 'est',
    'suis', 'es', 'sommes', 'êtes', 'sont', 'était', 'étais', 'étions', 'étiez',
    'étaient', 'été', 'avoir', 'ai', 'as', 'avons', 'avez', 'ont', 'avait', 'avais',
    'avions', 'aviez', 'avaient', 'eu', 'quand', 'comme', 'tout', 'tous', 'toute',
    'toutes', 'aussi', 'alors', 'ainsi', 'ici', 'là', 'très', 'bien', 'meme', 'même',
    'encore', 'deja', 'déjà', 'fut', 'fût', 'sera', 'seras', 'serai', 'serez',
    'serons', 'seront', 'peu', 'trop', 'afin', 'lorsque', 'apres', 'après', 'avant',
    'depuis', 'pendant', 'jusque', "jusqu'", 'celui', 'celle', 'ceux', 'celles',
    'cela', 'ceci', 'quel', 'quelle', 'quels', 'quelles',
}


def disambiguate_sense(gloss, french_context):
    """Si `gloss` a plusieurs sens (plusieurs lignes, ex. reo.pf "vt: battre,
    frapper,\nvt: tuer,") et qu'un seul de ces sens a un mot de CONTENU (pas
    un mot-outil, cf. FR_STOPWORDS) qui apparait tel quel dans le texte
    francais officiel du meme verset, retourne ce sens (la ligne complete)
    pour affichage prioritaire dans la bulle - sinon None (la bulle affiche
    alors la liste complete, comme avant cette fonction). Volontairement
    prudent : zero ou plusieurs sens correspondants => on ne tranche pas, cf.
    discussion utilisateur (mieux vaut s'abstenir que se tromper - la
    traduction du Livre de Mormon choisit souvent un synonyme different du
    mot generique donne par reo.pf/Fare Vana'a)."""
    lines = gloss.split('\n')
    if len(lines) < 2:
        return None
    fr_words = set(w.lower() for w in FR_WORD_RE.findall(french_context))
    if not fr_words:
        return None
    matched_lines = []
    for line in lines:
        m = GLOSS_CAT_RE.match(line)
        rest = m.group(1) if m else line
        words = [w.strip(' .') for w in rest.split(',') if w.strip(' .')]
        words = [w for w in words if w.lower() not in FR_STOPWORDS]
        if any(w.lower() in fr_words for w in words):
            matched_lines.append(line)
    if len(matched_lines) == 1:
        return matched_lines[0]
    return None


def wrap_tah_words(text, french_context=''):
    """Entoure chaque mot (ou groupe de 2 a 5 mots adjacents formant un verbe
    compose connu, ex. "haere mai" = venir, une seule bulle pour le groupe
    entier) ayant une glose dans tah_dict d'un <span class="tah-word"> pour
    le tap-to-translate - laisse tel quel tout mot absent du glossaire (nom
    propre, forme flechie...) ou tah_dict vide. Essaie toujours le plus long
    groupe d'abord (match exact requis contre tah_dict a chaque longueur -
    c'est ce qui evite les faux positifs, pas une liste de POS autorises).
    `french_context` (texte francais du meme verset/entree) sert uniquement
    a tenter disambiguate_sense - laisse vide pour desactiver."""
    if not tah_dict:
        return text

    matches = list(TAH_WORD_RE.finditer(text))
    if not matches:
        return text

    out = []
    last_end = 0
    i = 0
    while i < len(matches):
        matched_phrase = False
        max_len = min(MAX_PHRASE_WORDS, len(matches) - i)
        for span in range(max_len, 1, -1):
            group = matches[i:i + span]
            if any(text[group[j].end():group[j + 1].start()] != ' ' for j in range(len(group) - 1)):
                continue
            phrase_key = ' '.join(tah_normalize(g.group(0)) for g in group)
            if phrase_key in tah_dict:
                sense = disambiguate_sense(tah_dict[phrase_key], french_context)
                sense_attr = f' data-sense="{html_lib.escape(sense)}"' if sense else ''
                out.append(text[last_end:group[0].start()])
                out.append(f'<span class="tah-word" data-w="{phrase_key}"{sense_attr}>{text[group[0].start():group[-1].end()]}</span>')
                last_end = group[-1].end()
                i += span
                matched_phrase = True
                break
        if matched_phrase:
            continue
        m = matches[i]
        key = tah_normalize(m.group(0))
        if key in tah_dict:
            sense = disambiguate_sense(tah_dict[key], french_context)
            sense_attr = f' data-sense="{html_lib.escape(sense)}"' if sense else ''
            out.append(text[last_end:m.start()])
            out.append(f'<span class="tah-word" data-w="{key}"{sense_attr}>{m.group(0)}</span>')
            last_end = m.end()
        i += 1
    out.append(text[last_end:])
    return ''.join(out)


TAH_ONES = ['', 'hō’ē', 'piti', 'toru', 'maha', 'pae', 'ono', 'hitu', 'va’u', 'iva']


def tahitian_number(n):
    """Ecrit un nombre (1-999, suffisant pour les dates des resumes de
    chapitre 1 - max 600) en toutes lettres tahitiennes. Regle deduite du
    vrai texte scripturaire deja present sur ce site (pas invente) :
    centaines en "X hānere" (Helamana 14:2 "ono hānere matahiti" = 600 ans),
    dizaines en "X ’ahuru" (1 Nephi 3:31 "pae ’ahuru" = 50, Alma 56:9 "toru
    ’ahuru" = 30), unite finale liee par "’e ma X" des qu'une centaine ou une
    dizaine precede (Alma 56:9 "pae ’ahuru ’e ma pae" = 55, Alma 1 Nephi 4:10
    "hō’ē ’ahuru ’e ma piti" = 12)."""
    if n <= 0:
        return str(n)
    hundreds, remainder = divmod(n, 100)
    tens, units = divmod(remainder, 10)
    parts = []
    if hundreds:
        parts.append(f'{TAH_ONES[hundreds]} hānere')
    if tens:
        parts.append(f'{TAH_ONES[tens]} ’ahuru')
    if units:
        parts.append(f'’e ma {TAH_ONES[units]}' if parts else TAH_ONES[units])
    return ' '.join(parts)


# Repere uniquement la queue "NNN[–NNN] H.M./M.M." en toute fin des resumes
# de chapitre 1 (FIRST_CHAPTER_SUMMARY plus bas) - jamais ailleurs dans le
# texte tahitien, donc aucun risque de toucher un chiffre hors de ce
# contexte precis. Ancre sur $ plutot que sur le mot "Fātata" qui precede :
# wrap_tah_words (deja applique avant cet appel) enveloppe "Fātata" dans un
# <span class="tah-word"> (present dans tah_dict), donc il n'est plus
# directement adjacent au chiffre dans le texte deja transforme.
TAH_DATE_TAIL_RE = re.compile(r'(\d+(?:–\d+)?)(\s*(?:H\.M\.|M\.M\.))\s*$')


def wrap_tah_dates(text):
    """Entoure chaque nombre de la date de fin de resume (ex. "588" et "570"
    dans "... Fātata 588–570 H.M.") d'un <span class="tah-date"> avec son
    ecriture tahitienne en toutes lettres en data-words - au tap, script.js
    reutilise directement showPopup() du tap-to-translate (meme bulle
    visuelle) avec ce texte, sans passer par le dictionnaire tah_dict.json."""
    def repl(m):
        nums, suffix = m.group(1), m.group(2)
        wrapped = [
            f'<span class="tah-date" data-words="{html_lib.escape(tahitian_number(int(part)))}">{part}</span>'
            for part in nums.split('–')
        ]
        return '–'.join(wrapped) + suffix
    return TAH_DATE_TAIL_RE.sub(repl, text, count=1)


# ---------------------------------------------------------------------------
# Volume 3 source : Book of Mormon Study Guide (commentaire par verset)
# ---------------------------------------------------------------------------

# Le guide nomme ses livres en anglais complet, le Livre de Mormon en
# abreviations francaises - et le guide n'a PAS de section pour "Words of
# Mormon" (aucun commentaire ecrit pour ce livre d'un seul chapitre). On fait
# donc correspondre les deux sources par nom, jamais par position.
BOOK_NAME_MAP = {
    '1 Ne': '1 Nephi', '2 Ne': '2 Nephi', 'Jacob': 'Jacob', 'Enos': 'Enos',
    'Jarom': 'Jarom', 'Omni': 'Omni', 'W Of M': 'Words of Mormon',
    'Mosiah': 'Mosiah', 'Alma': 'Alma', 'Hel': 'Helaman', '3 Ne': '3 Nephi',
    '4 Ne': '4 Nephi', 'Morm': 'Mormon', 'Ether': 'Ether', 'Moro': 'Moroni',
}

# Nom complet francais affiche (accordeon d'accueil + <h1> de chaque page,
# guides inclus) - book_title (l'abrege ci-dessus) reste utilise tel quel
# comme cle interne (BOOK_NAME_MAP, guide_chapters_by_bom_idx...), jamais
# remplace directement, pour ne rien casser dans le matching guide<->BdM.
BOOK_TITLE_FR_FULL = {
    '1 Ne': '1 Néphi', '2 Ne': '2 Néphi', 'Jacob': 'Jacob', 'Enos': 'Énos',
    'Jarom': 'Jarom', 'Omni': 'Omni', 'W Of M': 'Paroles de Mormon',
    'Mosiah': 'Mosiah', 'Alma': 'Alma', 'Hel': 'Hélaman', '3 Ne': '3 Néphi',
    '4 Ne': '4 Néphi', 'Morm': 'Mormon', 'Ether': 'Éther', 'Moro': 'Moroni',
}


def book_display_title(title):
    return BOOK_TITLE_FR_FULL.get(title, title)


def chapter_display_title(book_title, raw_title):
    """raw_title est toujours '{book_title} Chapitre N' (source) - ne
    remplace que le prefixe abrege par le nom complet, garde le reste
    (numero de chapitre) tel quel plutot que de le reconstruire."""
    full = book_display_title(book_title)
    if full != book_title and raw_title.startswith(book_title + ' '):
        return full + raw_title[len(book_title):]
    return raw_title


# Noms officiels tahitiens (churchofjesuschrist.org, ?lang=tah - verifie via
# curl direct sur les entetes de navigation du BdM, pas WebFetch) - les noms
# propres (Nephi, Alma, Moroni...) restent proches/identiques au francais,
# mais Enos/Jacob/Jarom/Omni/Mosiah/Helaman/Mormon/Ether ont une
# orthographe tahitienne distincte (Enosa, Iakoba, Iaroma, Omoni, Mosia,
# Helamana, Moromona, Etera). Utilise uniquement pour les pages
# chapters-tah - le francais reste la reference pour chapters-fr.
BOOK_TITLE_TAH_FULL = {
    '1 Ne': '1 Nephi', '2 Ne': '2 Nephi', 'Jacob': 'Iakoba', 'Enos': 'Enosa',
    'Jarom': 'Iaroma', 'Omni': 'Omoni', 'W Of M': 'Mau Parau a Moromona',
    'Mosiah': 'Mosia', 'Alma': 'Alama', 'Hel': 'Helamana', '3 Ne': '3 Nephi',
    '4 Ne': '4 Nephi', 'Morm': 'Moromona', 'Ether': 'Etera', 'Moro': 'Moroni',
}


def book_display_title_tah(title):
    return BOOK_TITLE_TAH_FULL.get(title, title)


def chapter_display_title_tah(book_title, raw_title):
    """Meme logique que chapter_display_title, mais traduit aussi 'Chapitre'
    en 'Pene' (mot officiel tahitien, confirme sur churchofjesuschrist.org
    ?lang=tah - l'entete de chapitre y affiche juste 'Pene N')."""
    full = book_display_title_tah(book_title)
    prefix = book_title + ' Chapitre'
    if raw_title.startswith(prefix):
        return f'{full} Pene{raw_title[len(prefix):]}'
    return raw_title


def parse_guide_source(path):
    with open(path, 'r', encoding='utf-8') as file:
        # html.parser (pas lxml) : sur ce fichier, lxml imbrique a tort chaque
        # <section> dans la precedente (probablement une balise mal fermee
        # ailleurs dans le document), ce qui fait qu'une page de chapitre
        # engloberait tout ce qui suit. html.parser garde les sections
        # correctement independantes.
        soup = BeautifulSoup(file, 'html.parser')

    sections = soup.find_all('section', id=True)
    intro_items = []
    books_by_name = {}  # nom complet -> {chapter_num: {'title':..., 'section':...}}

    for sec in sections:
        h2 = sec.find('h2')
        if not h2:
            continue
        title = h2.get_text(strip=True)
        tokens = title.split()

        if not tokens or not tokens[-1].isdigit():
            intro_items.append({'title': title, 'section': sec})
            continue

        chapter_num = int(tokens[-1])
        book_name = ' '.join(tokens[:-1])
        books_by_name.setdefault(book_name, {})[chapter_num] = {'title': title, 'section': sec}

    # Pose une ancre id="vN" sur chaque <h4> de reference verset, regroupe ce
    # <h4> et tout ce qui le suit (jusqu'au <h4> suivant) dans un
    # <div class="guide-entry" id="vN"> - pour pouvoir isoler une seule
    # entree a l'affichage au lieu de montrer tout le chapitre en dessous -
    # et indexe (nom_de_livre, chapitre, verset) -> ancre.
    verse_index_by_name = {}
    for book_name, chapters in books_by_name.items():
        for chap_num, chapter in chapters.items():
            seen = {}
            for h4 in chapter['section'].find_all('h4'):
                text = h4.get_text(' ', strip=True)
                m = VERSE_REF_RE.search(text)
                if not m:
                    continue
                h4_chap, h4_verse = int(m.group(1)), int(m.group(2))
                h4_verse_end = int(m.group(3)) if m.group(3) else h4_verse
                seen[(h4_chap, h4_verse)] = seen.get((h4_chap, h4_verse), 0) + 1
                n = seen[(h4_chap, h4_verse)]
                anchor_id = f'v{h4_verse}' if n == 1 else f'v{h4_verse}-{n}'

                wrapper = soup.new_tag('div')
                wrapper['class'] = 'guide-entry'
                wrapper['id'] = anchor_id
                # Plage de versets couverte par cette entree (souvent un seul
                # verset, parfois une plage genre "2:8-13") - utilisee plus
                # tard pour prefixer le texte du/des verset(s) francais avant
                # le commentaire lors du Copier/Partager.
                wrapper['data-verse-start'] = str(h4_verse)
                wrapper['data-verse-end'] = str(h4_verse_end)
                h4.insert_before(wrapper)
                node = h4
                while node is not None and not (node is not h4 and getattr(node, 'name', None) == 'h4'):
                    nxt = node.next_sibling
                    wrapper.append(node.extract())
                    node = nxt

                key = (book_name, h4_chap, h4_verse)
                if key not in verse_index_by_name:
                    verse_index_by_name[key] = anchor_id

    return intro_items, books_by_name, verse_index_by_name


# Le source du guide surligne des citations en rouge sous plusieurs
# notations incoherentes (annees d'edition manuelle differente) :
# <font color="#b22222">, style="color:#b22222"/"color: rgb(178, 34, 34)"
# (meme couleur, notations differentes), et des variantes de rouge/marron
# proches (maroon, #c00000, #990000, #a52a2a) - mesure sur tout le corpus
# avant de coder : l'ancienne regle CSS (font[color] uniquement) ne
# couvrait que 24 occurrences sur plus de 2900. Recolore directement les
# attributs ici plutot que d'empiler des selecteurs CSS pour chaque
# notation - une seule regle Python couvre toutes les variantes trouvees.
GUIDE_RED_FAMILY = {
    '#b22222', 'rgb(178, 34, 34)', 'rgb(178,34,34)', 'maroon',
    '#c00000', '#990000', '#a52a2a',
}
GUIDE_STYLE_COLOR_RE = re.compile(r'(?<!background-)color\s*:\s*([^;]+)', re.IGNORECASE)


def recolor_guide_citations(section_tag):
    for tag in section_tag.find_all(style=True):
        def repl(m):
            if m.group(1).strip().lower() in GUIDE_RED_FAMILY:
                return 'color: var(--guide1-color)'
            return m.group(0)
        new_style = GUIDE_STYLE_COLOR_RE.sub(repl, tag['style'])
        if new_style != tag['style']:
            tag['style'] = new_style
    for tag in section_tag.find_all('font', color=True):
        if tag['color'].strip().lower() in GUIDE_RED_FAMILY:
            del tag['color']
            existing = tag.get('style', '')
            tag['style'] = (existing + '; ' if existing else '') + 'color: var(--guide1-color)'


def guide_section_content_html(section_tag):
    """HTML interne d'une section de guide, sans son <h2> ni le lien 'back to top'."""
    h2 = section_tag.find('h2')
    if h2:
        h2.decompose()
    back_to_top = section_tag.find('a', class_='back-to-top')
    if back_to_top:
        back_to_top.decompose()
    recolor_guide_citations(section_tag)
    return section_tag.decode_contents()


# ---------------------------------------------------------------------------
# Volume 6 source : 2e Study Guide, "Start to Finish" (meme auteur Valletta,
# edition differente/plus complete que le volume 3 ci-dessus - structure HTML
# radicalement differente : export InDesign, <section id="chapitre-N">
# generique en ordre de lecture (rien a voir avec les vrais numeros de
# chapitre BdM), un seul <p class="Chapter-Number"> par section donnant
# "1 Nephi 1" etc., et le decoupage en entrees se fait via
# <p class="commentary-subhead"> ("1 Nephi 1:1-3. Nephi Begins His Record")
# plutot que via des <h4> comme le volume 3. Source deja nettoyee des <img>
# avant d'etre commitee (fichier source brut = 18 Mo d'images en base64,
# exigence utilisateur "sans les images").
#
# Illustrations reintegrees a part (GUIDE2_CHART_IMAGES ci-dessous) plutot
# que directement dans le flux du parseur ci-dessus : la copie disponible en
# Bibliotheque Calibre pour recuperer les images (meme livre, meme contenu)
# utilise une casse de classes differente de la source deja commitee
# (ex. "chapter-number" au lieu de "Chapter-Number") - probablement une
# reconversion Calibre posterieure a l'import initial - donc pas fiable pour
# retoucher le parseur existant deja verifie (811 versets). Sur les 1469
# <img> de cette copie, 1437 sont le meme fleuron decoratif repete
# ("leaf2.jpg", equivalent du "Dingbat"/frame-3 deja exclu ici) - les 32
# images UNIQUES restantes sont de vraies planches ("Charting the Book of
# Mormon" notamment), localisees une par une (fichier, livre/chapitre,
# legende si credit photo reconnu) par script sur cette copie puis
# redimensionnees/recompressees (800px, qualite 80) et copiees dans
# book-of-mormon-study-guide-2/images/ - 5 d'entre elles sont dans un
# apercu general en annexe (editions du Livre de Mormon, guide de
# prononciation) sans chapitre BdM unique auquel les rattacher, exclues
# comme le reste du contenu hors-perimetre de ce volume.
# ---------------------------------------------------------------------------

GUIDE2_DASH_RE = re.compile('[‐-―]')

GUIDE2_CHART_IMAGES = [
    ('000001.jpg', '1 Nephi', 1, None),
    ('000022.jpg', '1 Nephi', 2, 'Intellectual Reserve, Inc. Used by permission.'),
    ('000027.jpg', '1 Nephi', 10, 'filk47/Thinkstock'),
    ('000026.jpg', '1 Nephi', 16, 'Warren Aston. Used by permission.'),
    ('000017.jpg', '1 Nephi', 20, None),
    ('000003.jpg', '2 Nephi', 27, 'Intellectual Reserve, Inc. Used by permission.'),
    ('000012.jpg', '2 Nephi', 28, 'David Frazier Photography. Used by permission.'),
    ('000033.jpg', '2 Nephi', 30, 'Clint Clearly/Shutterstock.'),
    ('000020.jpg', '2 Nephi', 33, None),
    ('000006.jpg', 'Words of Mormon', 1, None),
    ('000010.jpg', 'Mosiah', 7, 'Intellectual Reserve, Inc. Used by permission.'),
    ('000025.jpg', 'Mosiah', 15, None),
    ('000016.jpg', 'Alma', 5, 'Intellectual Reserve, Inc. Used by permission.'),
    ('000023.jpg', 'Alma', 14, 'Eldon Keith Linschoten, © Intellectual Reserve, Inc. Used by permission.'),
    ('000029.jpg', 'Alma', 60, 'Public domain.'),
    ('000002.jpg', 'Helaman', 7, 'Intellectual Reserve, Inc. Used by permission.'),
    ('000011.jpg', 'Helaman', 11, None),
    ('000015.jpg', '3 Nephi', 1, None),
    ('000032.jpg', '3 Nephi', 5, 'Tom Lovell, © Intellectual Reserve, Inc. Used by permission.'),
    ('000004.jpg', '3 Nephi', 18, None),
    ('000007.jpg', '3 Nephi', 27, 'Intellectual Reserve, Inc. Used by permission.'),
    ('000008.jpg', '4 Nephi', 1, 'Intellectual Reserve, Inc. Used by permission.'),
    ('000014.jpg', 'Mormon', 5, 'Public domain.'),
    ('000018.jpg', 'Ether', 7, 'Welch and Welch (expanded from the work of Lee Prince), Charting the Book of Mormon, chart 31; used by permission.'),
    ('000034.jpg', 'Ether', 12, None),
    ('000021.jpg', 'Moroni', 10, 'Public domain.'),
    ('000030.jpg', 'Moroni', 10, 'Courtesy Intellectual Reserve, Inc.'),
]


def parse_guide2_source(path):
    with open(path, 'r', encoding='utf-8') as file:
        soup = BeautifulSoup(file, 'html.parser')

    books_by_name = {}  # nom complet (meme convention que BOOK_NAME_MAP) -> {chapter_num: {'title','section'}}
    for sec in soup.find_all('section', id=True):
        chap_p = sec.find('p', class_='Chapter-Number')
        if not chap_p:
            continue  # page de garde/TOC/copyright, pas un chapitre de commentaire
        title = chap_p.get_text(' ', strip=True)
        tokens = title.split()
        if not tokens or not tokens[-1].isdigit():
            continue
        chapter_num = int(tokens[-1])
        book_name = ' '.join(tokens[:-1])
        books_by_name.setdefault(book_name, {})[chapter_num] = {'title': title, 'section': sec}

    # Meme principe que parse_guide_source() (un <div class="guide-entry"
    # id="vN"> isolable par question), mais keye sur CHAQUE QUESTION
    # individuelle (span.commentary-head) plutot que sur le
    # commentary-subhead qui couvre toute une plage de versets - chaque
    # question porte sa propre citation "(chap:verset)" (ex. "What does
    # goodly mean? (1:1)"), donc plusieurs questions peuvent cibler le meme
    # verset -> meme pager "1/N" que le guide Gospel Doctrine quand on
    # arrive dessus par le signet. Une question stylee (ex. mot en italique)
    # peut se retrouver coupee en plusieurs <span class="commentary-head">
    # consecutifs - la citation atterrit alors dans le DERNIER span, celui
    # qui matche VERSE_REF_RE ; les spans precedents (sans match) sont
    # simplement ignores puisque le paragraphe <p class="commentary"> parent
    # est de toute facon englouti par le span qui matche (aucune perte).
    verse_index_by_name = {}
    for book_name, chapters in books_by_name.items():
        for chap_num, chapter in chapters.items():
            seen = {}
            for head_span in chapter['section'].find_all('span', class_='commentary-head'):
                commentary_p = head_span.find_parent('p', class_='commentary')
                if commentary_p is None:
                    continue
                text = GUIDE2_DASH_RE.sub('-', head_span.get_text(' ', strip=True))
                m = VERSE_REF_RE.search(text)
                if not m:
                    continue
                v_start = int(m.group(2))
                seen[v_start] = seen.get(v_start, 0) + 1
                n = seen[v_start]
                anchor_id = f'v{v_start}' if n == 1 else f'v{v_start}-{n}'

                wrapper = soup.new_tag('div')
                wrapper['class'] = 'guide-entry'
                wrapper['id'] = anchor_id
                wrapper['data-verse-start'] = str(v_start)
                wrapper['data-verse-end'] = str(v_start)
                commentary_p.insert_before(wrapper)
                node = commentary_p
                while node is not None and not (
                    node is not commentary_p and getattr(node, 'name', None) == 'p'
                    and node.get('class') and (
                        'commentary' in node.get('class') or 'commentary-subhead' in node.get('class')
                    )
                ):
                    nxt = node.next_sibling
                    wrapper.append(node.extract())
                    node = nxt

                key = (book_name, chap_num, v_start)
                if key not in verse_index_by_name:
                    verse_index_by_name[key] = anchor_id

    # Planches ("Charting the Book of Mormon" et autres) - voir
    # GUIDE2_CHART_IMAGES plus haut. Ajoutees en fin de chapitre, sans
    # signet (pas de verset precis auquel les rattacher) - meme principe
    # que les survols de chapitre/plage de Verse by Verse (guide3).
    for fname, book_name, chap_num, credit in GUIDE2_CHART_IMAGES:
        chapter = books_by_name.get(book_name, {}).get(chap_num)
        if chapter is None:
            continue
        wrapper = soup.new_tag('div')
        wrapper['class'] = 'guide-entry'
        img = soup.new_tag('img')
        img['src'] = f'../../book-of-mormon-study-guide-2/images/{fname}'
        wrapper.append(img)
        if credit:
            cap = soup.new_tag('figcaption')
            cap.string = credit
            wrapper.append(cap)
        chapter['section'].append(wrapper)

    return books_by_name, verse_index_by_name


def guide2_section_content_html(section_tag):
    """HTML interne d'une section guide2 : les paires question/reponse (une
    par <div class="guide-entry">, deja decoupees par parse_guide2_source),
    y compris les citations etendues qu'elles contiennent (Extended_Content_1
    - 850 blocs sur 857 sont deja englobes dans un guide-entry par le
    sibling-walk de parse_guide2_source, simplement retires ici avant ce
    fix ; les 7 restants, hors de toute entree, restent exclus comme le
    reste du contenu sans verset auquel se rattacher). Jamais de texte de
    verset duplique (deja affiche cote Livre de Mormon), jamais de resume de
    chapitre ni de sous-titre de plage de versets. Le numero de chapitre est
    aussi retire, deja rendu par notre propre <h1>/<h2> de page."""
    chap_p = section_tag.find('p', class_='Chapter-Number')
    if chap_p:
        chap_p.decompose()
    for tag in section_tag.find_all(
        ['p', 'div'],
        class_=['verse', 'studySummary', 'frame-3', 'commentary-subhead']
    ):
        tag.decompose()
    # Cadre "BOOKSHELF EXTENDED CONTENT" de la source (bordure/fond
    # turquoise, voir regle CSS .guide2-extended) - classe ajoutee plutot
    # que substituee, la source garde son nom d'origine sans consequence.
    for ext in section_tag.find_all('div', class_='Extended_Content_1'):
        ext['class'] = ext.get('class', []) + ['guide2-extended']
    # Paragraphes de question/reponse restes orphelins (hors de tout
    # guide-entry) : le texte d'introduction avant la toute premiere
    # question d'un chapitre, ou une question dont la citation verset n'a
    # jamais matche (aucun span.commentary-head du paragraphe).
    for cls in ('commentary', 'commentary-second-para'):
        for stray in section_tag.find_all('p', class_=cls):
            if stray.find_parent('div', class_='guide-entry') is None:
                stray.decompose()
    return section_tag.decode_contents()


# ---------------------------------------------------------------------------
# Volume 7 source : Verse by Verse Book of Mormon (D. Kelly Ogden) - export
# Calibre generique (comme le Livre de Mormon anglais), aucune balise
# semantique (section/hN) : tout repose sur des classes calibre_N decouvertes
# par inspection structurelle du fichier source :
#   - p.calibre_9  : titre de livre (19x - les 15 vrais livres + avant-propos
#     "Preface"/"Introduction"/"Sources"... hors scope, ignores)
#   - p.calibre_10 : en-tetes de reference, granularite MIXTE - soit un
#     survol de chapitre/plage sans verset precis ("1 Nephi 8",
#     "2 Nephi 1-4"), soit une citation verset precise ("1 Nephi 1:1-3"),
#     parfois suivie d'une parenthese de renvoi Isaie ("(Isaiah 48)") - aussi
#     un doublon du titre de livre en toutes lettres (ignore, deja notre
#     <h1>). Meme piege de tiret Unicode que guide2 (GUIDE2_DASH_RE reutilise
#     ici), plus un espace insecable (\xa0) trouve entre certains numeros de
#     livre et leur nom ("3\xa0Nephi").
#   - p.calibre_11 : en-tete "Note"/"Notes" (systeme de notes de bas de page
#     numerotees, liens <a href="#calibre_link-N"> vers une ancre vide plus
#     loin dans le document) - fusionnees dans l'entree courante comme un
#     paragraphe de continuation plutot que gardees comme un renvoi separe
#     (decision utilisateur - le contenu de la note est garde, pas le lien).
# Les autres classes de <p> (calibre_5/6/7/15/17...) sont du texte de
# commentaire ordinaire. Un simple soup.find_all('p') suffit a lire le
# document dans l'ordre de lecture - les <div class="calibre"/"mbp_pagebreak">
# englobants ne sont que du decoupage de page Calibre, pas une hierarchie
# semantique (verifie : le flux de <p> reste coherent sans jamais consulter
# ces div).
# Les 63 en-tetes de survol (chapitre seul ou plage) n'ont pas de verset
# precis -> pas de signet, juste un bloc affiche en tete de la page du
# PREMIER chapitre de la plage (decision utilisateur).
# ---------------------------------------------------------------------------

VV_BOOK_TITLE_MAP = {
    'The First Book of Nephi': '1 Nephi', 'The Second Book of Nephi': '2 Nephi',
    'The Book of Jacob': 'Jacob', 'The Book of Enos': 'Enos', 'The Book of Jarom': 'Jarom',
    'The Book of Omni': 'Omni', 'The Words of Mormon': 'Words of Mormon',
    'The Book of Mosiah': 'Mosiah', 'The Book of Alma': 'Alma', 'The Book of Helaman': 'Helaman',
    'The Third Book of Nephi': '3 Nephi', 'The Fourth Book of Nephi': '4 Nephi',
    'The Book of Mormon': 'Mormon', 'The Book of Ether': 'Ether', 'The Book of Moroni': 'Moroni',
}

VV_BOOK_PREFIX_RE = re.compile(
    r'^(' + '|'.join(re.escape(b) for b in sorted(VV_BOOK_TITLE_MAP.values(), key=len, reverse=True)) + r')\s+(.+)$'
)
VV_TRAILING_PAREN_RE = re.compile(r'\s*\(([^()]*)\)\s*$')
VV_CHAPTER_ONLY_RE = re.compile(r'^(\d+)(?:\s*-\s*(\d+))?$')


def parse_vv_source(path):
    with open(path, 'r', encoding='utf-8') as file:
        soup = BeautifulSoup(file, 'html.parser')

    books_by_name = {}  # nom court -> {chapter_num: {'title', 'section' (Tag synthetique)}}
    verse_index_by_name = {}  # (book_name, chap_num, verse_num) -> anchor_id
    seen_by_book_chapter = {}  # (book_name, chap_num) -> {verse_start: count}

    def get_chapter_section(book_name, chap_num):
        chapters = books_by_name.setdefault(book_name, {})
        if chap_num not in chapters:
            chapters[chap_num] = {'title': f'{book_name} {chap_num}', 'section': soup.new_tag('div')}
        return chapters[chap_num]['section']

    state = {'current_entry': None}

    for p in soup.find_all('p'):
        cls = p.get('class') or []
        text = p.get_text(' ', strip=True).replace('\xa0', ' ')

        if 'calibre_9' in cls:
            state['current_entry'] = None
            continue

        if 'calibre_10' in cls:
            if text in VV_BOOK_TITLE_MAP:
                continue  # doublon du titre de livre, deja notre <h1>
            m = VV_BOOK_PREFIX_RE.match(text)
            if not m:
                # meme classe calibre_10 reutilisee par la source pour les
                # legendes de carte juste apres une <img> (ex. "Possible
                # route of Lehi's journey") - si on reinitialisait
                # bêtement l'entree ici, le paragraphe de corps SUIVANT
                # (parfois substantiel) etait perdu (bug trouve sur
                # 1 Nephi 2:4-5 : tout un 2e paragraphe disparaissait).
                last = state['current_entry'].contents[-1] if (
                    state['current_entry'] is not None and state['current_entry'].contents
                ) else None
                if last is not None and last.find('img'):
                    caption = soup.new_tag('figcaption')
                    caption.string = text
                    state['current_entry'].append(caption)
                else:
                    state['current_entry'] = None
                continue  # "Introduction to Isaiah"... ignore (hors perimetre)
            book_name, remainder = m.group(1), m.group(2)
            pm = VV_TRAILING_PAREN_RE.search(remainder)
            ref_extra = None
            if pm:
                ref_extra = pm.group(1)
                remainder = remainder[:pm.start()].strip()
            remainder = GUIDE2_DASH_RE.sub('-', remainder)

            if ':' in remainder:
                vm = VERSE_REF_RE.search(remainder)
                if not vm:
                    state['current_entry'] = None
                    continue
                chap_num = int(vm.group(1))
                v_start = int(vm.group(2))
                v_end = int(vm.group(3)) if vm.group(3) else v_start
                section = get_chapter_section(book_name, chap_num)
                key = (book_name, chap_num)
                seen = seen_by_book_chapter.setdefault(key, {})
                seen[v_start] = seen.get(v_start, 0) + 1
                n = seen[v_start]
                anchor_id = f'v{v_start}' if n == 1 else f'v{v_start}-{n}'
                wrapper = soup.new_tag('div')
                wrapper['class'] = 'guide-entry'
                wrapper['id'] = anchor_id
                wrapper['data-verse-start'] = str(v_start)
                wrapper['data-verse-end'] = str(v_end)
                section.append(wrapper)
                state['current_entry'] = wrapper
                idx_key = (book_name, chap_num, v_start)
                if idx_key not in verse_index_by_name:
                    verse_index_by_name[idx_key] = anchor_id
            else:
                cm = VV_CHAPTER_ONLY_RE.match(remainder)
                if not cm:
                    state['current_entry'] = None
                    continue
                chap_start = int(cm.group(1))
                section = get_chapter_section(book_name, chap_start)
                wrapper = soup.new_tag('div')
                wrapper['class'] = 'vv-overview'
                label = soup.new_tag('p')
                label['class'] = 'vv-overview-label'
                label.string = f'{book_name} {remainder}' + (f' ({ref_extra})' if ref_extra else '')
                wrapper.append(label)
                section.append(wrapper)
                state['current_entry'] = wrapper
            continue

        if 'calibre_11' in cls:
            if state['current_entry'] is not None and text in ('Note', 'Notes'):
                label = soup.new_tag('p')
                label['class'] = 'vv-note-label'
                label.string = text
                state['current_entry'].append(label)
            continue

        # Paragraphe de corps ordinaire (commentaire ou texte de note fusionne).
        if state['current_entry'] is None:
            continue
        node = p.extract()
        for a in node.find_all('a'):
            a.unwrap()
        # Les cartes/illustrations restent - hotlink impossible (source
        # locale Calibre, pas un site public) donc les fichiers sont
        # copies tels quels dans verse-by-verse-book-of-mormon/images/ (11
        # images de contenu reelles sur 13 - le logo editeur et la
        # couverture, jamais rattaches a une entree, restent exclus sans
        # code dedie : leur <p> tombe hors de tout current_entry valide).
        for img in node.find_all('img'):
            src = img.get('src')
            if src:
                img['src'] = f'../../verse-by-verse-book-of-mormon/images/{os.path.basename(src)}'
            for attr in ('class', 'alt'):
                if img.has_attr(attr):
                    del img[attr]
        state['current_entry'].append(node)

    return books_by_name, verse_index_by_name


def vv_section_content_html(section_tag):
    return section_tag.decode_contents()


# ---------------------------------------------------------------------------
# Volume "Book of Mormon Student Manual" (churchofjesuschrist.org, francais) -
# 56 pages scrapees dans book-of-mormon-student-manual/NN-slug.html (source
# publique de l'Eglise, commitee telle quelle comme les autres guides).
# Chaque entree verset est un <section><header><h2>Livre C:V . Titre</h2>
# </header><ul>...</ul></section> - le <h2> est parfois une citation seule
# sans titre, ou une citation multiple ("3:19-20 ; 5:11-14") dont seule la
# premiere est retenue comme ancre. 3 fichiers source (2 Ne 4-8, Enos-Paroles
# de Mormon, Alma 1-4) utilisent <h3> a la place de <h2> pour ce meme gabarit
# - sans fallback ces chapitres entiers restaient vides malgre un contenu
# source bien present (confirme : Enos/Paroles de Mormon 100% absents avant
# ce fix). Fidelite totale avec la page LDS visee (demande explicite) : les 4
# sections non liees a un verset unique (Introduction, Points a mediter,
# Idees de taches, preambule de livre) sont desormais rattachees a la
# premiere/derniere reference verset trouvee dans la page source, de meme
# que les titres de synthese couvrant une plage de chapitres ("2 Nephi
# 17-24 . Apercu et contexte", rattaches au 1er chapitre de la plage).
# ---------------------------------------------------------------------------

FR_TO_EN_BOOK = {BOOK_TITLE_FR_FULL[k]: v for k, v in BOOK_NAME_MAP.items()}
STUDENT_MANUAL_BOOK_ALT = '|'.join(re.escape(b) for b in sorted(FR_TO_EN_BOOK, key=len, reverse=True))
# Le verset (groupes 4-5) exige un ":" explicite - sans lui, une plage de
# chapitres ("Mosiah 9-22") ou un chapitre nu ("Ether 5") reste valide mais
# vstart=None (titre de synthese, rattache au 1er chapitre de la plage, pas
# de signet possible faute de verset precis). .search() (pas .match()) car
# un seul fichier place la citation APRES le titre, entre parentheses
# ("Message de Nephi aux Juifs ( 2 Nephi 25:10-20 )").
STUDENT_MANUAL_CITATION_RE = re.compile(
    rf'({STUDENT_MANUAL_BOOK_ALT})\s+(\d+)(?:\s*[-–—]\s*(\d+))?(?:\s*:\s*(\d+)(?:\s*[-–—]\s*(\d+))?)?'
)
STUDENT_MANUAL_INTRO_RE = re.compile(r'^Introduction\b', re.IGNORECASE)
STUDENT_MANUAL_COMMENTAIRE_RE = re.compile(r'ommentaire', re.IGNORECASE)
STUDENT_MANUAL_REFLECT_RE = re.compile(r'm.dit', re.IGNORECASE)
STUDENT_MANUAL_TASKS_RE = re.compile(r't.ches?', re.IGNORECASE)


def student_manual_parse_citation(text):
    """Cherche une reference Livre chapitre[-chapitre][:verset[-verset]]
    n'importe ou dans le titre. Retourne (book_name, chap_start, vstart,
    vend, titre) ou None si aucune reference exploitable. vstart est None
    pour un titre de synthese (chapitre nu ou plage de chapitres, pas de
    verset precis)."""
    m = STUDENT_MANUAL_CITATION_RE.search(text)
    if not m:
        return None
    book_name = FR_TO_EN_BOOK[m.group(1)]
    chap_start = int(m.group(2))
    vstart = int(m.group(4)) if m.group(4) else None
    vend = int(m.group(5)) if m.group(5) else vstart
    before, after = text[:m.start()].strip(), text[m.end():].strip()
    if before:
        title = before.rstrip(' (').strip() or None
    else:
        # Une reference secondaire peut s'intercaler avant le vrai titre
        # ("25:9 ; 30:18 . Le sermon...") - ne garder que ce qui suit le
        # dernier ". " precedant une majuscule/guillemet, jamais un
        # fragment de citation residuel.
        m2 = re.search(r'\.\s+(?=[A-ZÀ-Ý«])', after)
        title = after[m2.end():].strip() if m2 else None
    return book_name, chap_start, vstart, vend, title


def student_manual_body_nodes(sec, header):
    """Extrait les enfants directs de sec (hors header). Chaque <li>
    devient un <p> AU MEME NIVEAU que les autres paragraphes (jamais un
    <ul> imbrique) - sinon Copier/Partager (qui ne separe que les enfants
    directs de .guide-entry) fond tous les elements de la liste en un seul
    bloc de texte. Les illustrations (peintures, photos d'artefacts)
    restent - hotlink direct vers churchofjesuschrist.org comme le src deja
    present, meme principe que les images de BOM Evidence (guide7). Seule
    la legende change de structure : la source l'enveloppe dans
    <div class="credit"><p>...</p></div> (un <p> imbrique dans le <p> issu
    du <li> renomme plus haut, HTML invalide) - reecrite en <figcaption>,
    enfant direct du <figure>, pour reutiliser le style deja defini
    (.guide-content figcaption) et rester valide."""
    body_nodes = []
    for child in list(sec.children):
        if child is header or not getattr(child, 'name', None):
            continue
        node = child.extract()
        if node.name in ('ul', 'ol'):
            for li in node.find_all('li', recursive=False):
                li.name = 'p'
                body_nodes.append(li)
        else:
            body_nodes.append(node)
    for node in body_nodes:
        for a in node.find_all('a'):
            a.unwrap()
        for credit in node.find_all('div', class_='credit'):
            cap_p = credit.find('p')
            if cap_p:
                cap_p.name = 'figcaption'
                credit.replace_with(cap_p)
            else:
                credit.decompose()
    return body_nodes


def parse_student_manual_source(folder):
    soup_factory = BeautifulSoup('', 'html.parser')
    books_by_name = {}
    verse_index_by_name = {}
    seen_by_book_chapter = {}

    def get_chapter_section(book_name, chap_num):
        chapters = books_by_name.setdefault(book_name, {})
        if chap_num not in chapters:
            chapters[chap_num] = {'title': f'{book_name} {chap_num}', 'section': soup_factory.new_tag('div')}
        return chapters[chap_num]['section']

    def make_entry(head_text, body_nodes, book_name=None, chap_num=None, vstart=None, vend=None):
        wrapper = soup_factory.new_tag('div')
        wrapper['class'] = 'guide-entry'
        if head_text:
            head = soup_factory.new_tag('h4')
            head['class'] = 'student-manual-head'
            head.string = head_text
            wrapper.append(head)
        for node in body_nodes:
            wrapper.append(node)
        if vstart is not None:
            seen = seen_by_book_chapter.setdefault((book_name, chap_num), {})
            seen[vstart] = seen.get(vstart, 0) + 1
            n = seen[vstart]
            anchor_id = f'v{vstart}' if n == 1 else f'v{vstart}-{n}'
            wrapper['id'] = anchor_id
            wrapper['data-verse-start'] = str(vstart)
            wrapper['data-verse-end'] = str(vend if vend is not None else vstart)
            idx_key = (book_name, chap_num, vstart)
            if idx_key not in verse_index_by_name:
                verse_index_by_name[idx_key] = anchor_id
        return wrapper

    for fname in sorted(os.listdir(folder)):
        if not fname.endswith('.html'):
            continue
        with open(os.path.join(folder, fname), 'r', encoding='utf-8') as f:
            soup = BeautifulSoup(f, 'html.parser')
        article = soup.find('article') or soup

        all_secs = article.find_all('section')
        nested_ids = set()
        for s in all_secs:
            for c in s.find_all('section'):
                nested_ids.add(id(c))
        top_secs = [s for s in all_secs if id(s) not in nested_ids]

        commentaire_sec = None
        intro_sec = reflect_sec = tasks_sec = None
        trailing_extra = []
        for s in top_secs:
            header = s.find('header', recursive=False)
            h = header.find(['h2', 'h3']) if header else None
            title = h.get_text(' ', strip=True).replace('\xa0', ' ') if h else ''
            if STUDENT_MANUAL_COMMENTAIRE_RE.search(title):
                commentaire_sec = s
            elif STUDENT_MANUAL_INTRO_RE.match(title):
                intro_sec = s
            elif STUDENT_MANUAL_REFLECT_RE.search(title):
                reflect_sec = s
            elif STUDENT_MANUAL_TASKS_RE.search(title):
                tasks_sec = s
            elif not h:
                # anomalie rare (2/56 fichiers, ex. chapter-19/chapter-52) :
                # une 5e section top-level sans header du tout, simple suite
                # du bloc precedent (toujours Idees de taches en pratique).
                trailing_extra.append(s)

        book_seen_order = []  # (book_name, chap_start) dans l'ordre du document
        for sec in all_secs:
            header = sec.find('header', recursive=False)
            h = header.find(['h2', 'h3']) if header else None
            if not h:
                continue
            text = h.get_text(' ', strip=True).replace('\xa0', ' ')
            parsed = student_manual_parse_citation(text)
            if not parsed:
                continue
            book_name, chap_start, vstart, vend, title = parsed
            body_nodes = student_manual_body_nodes(sec, header)
            entry = make_entry(title, body_nodes, book_name, chap_start, vstart, vend)
            get_chapter_section(book_name, chap_start).append(entry)
            book_seen_order.append((book_name, chap_start))

        if not book_seen_order:
            # ex. chapter-1 "Keystone of Our Religion" : essai general sans
            # aucune citation de verset - aucun chapitre BdM unique auquel
            # le rattacher, reste hors perimetre comme avant ce fix.
            print(f"INFO guide5: aucune reference exploitable dans '{fname}' - ignore.")
            continue

        first_book, first_chap = book_seen_order[0]
        last_book, last_chap = book_seen_order[-1]

        lead_blocks = []
        if commentaire_sec is not None:
            first_child = commentaire_sec.find('section', recursive=False)
            if first_child is not None:
                fc_header = first_child.find('header', recursive=False)
                fc_h = fc_header.find(['h2', 'h3']) if fc_header else None
                fc_text = fc_h.get_text(' ', strip=True).replace('\xa0', ' ') if fc_h else ''
                if fc_h and not student_manual_parse_citation(fc_text):
                    # preambule de livre ("Le Premier livre de Nephi : Son
                    # regne et son ministere") - jamais de numero dedans,
                    # seule sa position (1er enfant direct de Commentaire)
                    # le distingue d'une vraie entree verset.
                    body_nodes = student_manual_body_nodes(first_child, fc_header)
                    lead_blocks.append(make_entry(fc_text or None, body_nodes))
        if intro_sec is not None:
            intro_header = intro_sec.find('header', recursive=False)
            body_nodes = student_manual_body_nodes(intro_sec, intro_header)
            lead_blocks.insert(0, make_entry('Introduction', body_nodes))

        trail_specs = [(reflect_sec, 'Points à méditer'), (tasks_sec, 'Idées de tâches')]
        trail_raw = []
        for sec, label in trail_specs:
            if sec is None:
                continue
            sec_header = sec.find('header', recursive=False)
            trail_raw.append((student_manual_body_nodes(sec, sec_header), label))
        if trail_raw and trailing_extra:
            body_nodes, _ = trail_raw[-1]
            for extra in trailing_extra:
                extra_header = extra.find('header', recursive=False)
                body_nodes.extend(student_manual_body_nodes(extra, extra_header))
        trail_blocks = [make_entry(label, body_nodes) for body_nodes, label in trail_raw]

        if lead_blocks:
            first_section = get_chapter_section(first_book, first_chap)
            for block in reversed(lead_blocks):
                first_section.insert(0, block)
        if trail_blocks:
            last_section = get_chapter_section(last_book, last_chap)
            for block in trail_blocks:
                last_section.append(block)

    return books_by_name, verse_index_by_name


def student_manual_section_content_html(section_tag):
    return section_tag.decode_contents()


# ---------------------------------------------------------------------------
# Volume "JWW Notes" (John W. Welch) - export Calibre generique (jww-notes/,
# meme famille que le Livre de Mormon anglais et Verse by Verse), mais SANS
# meme la classe calibre_N discriminante de ces deux-la : tout est
# <p class="calibre1">, la seule information structurelle disponible est le
# gras (<b>) - un <p> ne contenant QUE du gras ("bold-only") est un en-tete
# candidat, tout le reste est du corps de texte.
#
# Un en-tete bold-only n'est retenu comme ancre de verset QUE s'il commence
# par un nom de livre BdM reconnu (BOOK_NAME_MAP.values(), meme convention
# que les autres guides) suivi de "chapitre:verset" - tout en-tete bold-only
# qui ne matche pas (titres de section, "Further Reading", en-tetes de
# tableau comparatif, sous-decoupages internes du genre "7:10-16" sans nom de
# livre repete...) reinitialise state['current_entry'] a None, ce qui a pour
# effet de bord d'exclure AUTOMATIQUEMENT les pages hors-scope (section 1
# "Introductory Pages" en tete du livre, section 14 "Celebrating the
# Restoration"/"Easter Reflections" p.307-376) sans code de detection de
# section dedie - verifie par script qu'aucun en-tete bold-only de ces deux
# sections ne matche accidentellement le motif livre:chapitre:verset.
# Piege trouve et normalise avant matching : espaces multiples internes
# ("1  Nephi  3:3", artefact Word/InDesign), tiret Unicode non-ASCII (meme
# GUIDE2_DASH_RE que guide2/guide3), variante "I Nephi" (chiffre romain, 2
# occurrences) mappee explicitement vers "1 Nephi".
# Limite connue acceptee (rare, non corrigee au cas par cas) : de tres rares
# en-tetes entre parentheses genre "(Jacob 7:1-25)" servent de legende de
# colonne dans un tableau comparatif (3 occurrences) plutot que d'ancre de
# commentaire reel - traites comme une entree normale, le contenu qui suit
# (une cellule de tableau) devient son "commentaire", imperfection mineure
# du meme ordre que les 77 spans non apparies de guide2.
# Notes de bas de page (paragraphe commencant par le numero de la note suivi
# du texte, sans lien retour depuis le corps) fusionnees comme continuation,
# meme principe que guide3 (Verse by Verse) - le contenu est garde, seul le
# lien precis note<->numero est perdu.
# ---------------------------------------------------------------------------

JWW_BOOK_NAMES = sorted(set(BOOK_NAME_MAP.values()), key=len, reverse=True)
JWW_BOOK_PREFIX_RE = re.compile(r'^(' + '|'.join(re.escape(b) for b in JWW_BOOK_NAMES) + r')\s+(.+)$')
JWW_WHITESPACE_RE = re.compile(r'\s+')

# Source = PDF converti en HTMLZ (pas un export Calibre depuis un ebook comme
# les autres volumes) - chaque page imprimee laisse un en-tete/pied de page
# comme paragraphe ORDINAIRE (pas bold-only, donc pas filtre par la logique
# de reconnaissance d'en-tete ci-dessus) : numero de page seul ("309"),
# "N John W. Welch Notes"/"John W. Welch Notes" seul, glyphe ornemental de
# debut de page (""), et l'intitule courant du chapitre/plage repete
# sur chaque page ("Alma 8-12", parfois prefixe "2: 1 Nephi 1-7"). Sans ce
# filtre, ce bruit s'intercale au milieu du texte d'une entree (verifie en
# navigateur : "...16 John W. Welch Notes As you read..." colle en pleine
# phrase). Un vrai paragraphe de commentaire n'est jamais REDUIT a un simple
# numero ou a "Livre plage" seul, donc filtrer ces formes exactes ne perd
# aucun contenu reel.
JWW_TERMINAL_RE = re.compile(r'[.!?…][\'"’”)\]]*$')
JWW_BOOK_ALT = '|'.join(re.escape(b) for b in JWW_BOOK_NAMES)
JWW_NOISE_RE = re.compile(
    r'^\d{1,4}$'
    r'|^(\d{1,4}\s+)?John W\. Welch Notes$'
    r'|^$'
    r'|^$'
    r'|^\(.*[Cc]ontinued.*\)$'
    r'|^(?:\d+:\s*)?(?:' + JWW_BOOK_ALT + r')\s+\d+(?:[-‐-―]\d+)?$'
    r'|^(?:' + JWW_BOOK_ALT + r')(?:\s+\d+)?[-‐-―](?:' + JWW_BOOK_ALT + r')(?:\s+\d+)?$',
    re.IGNORECASE
)

JWW_FURTHER_READING_RE = re.compile(r'^Further Reading(?: and References)?$', re.IGNORECASE)
JWW_CAPTION_RE = re.compile(r'^(?:Figure|Fig\.|Table|Chart|Map)\s*\d+', re.IGNORECASE)


def title_is_table(title):
    return title.startswith('Order Passage Name')


def parse_jww_source(path):
    with open(path, 'r', encoding='utf-8') as file:
        soup = BeautifulSoup(file, 'html.parser')

    books_by_name = {}  # nom court -> {chapter_num: {'title', 'section' (Tag synthetique)}}
    verse_index_by_name = {}
    seen_by_book_chapter = {}

    def get_chapter_section(book_name, chap_num):
        chapters = books_by_name.setdefault(book_name, {})
        if chap_num not in chapters:
            chapters[chap_num] = {'title': f'{book_name} {chap_num}', 'section': soup.new_tag('div')}
        return chapters[chap_num]['section']

    # Source = PDF converti en HTMLZ : chaque LIGNE imprimee devient son
    # propre <p>, pas chaque paragraphe (verifie : un paragraphe de plusieurs
    # lignes se decoupe en autant de <p> que de lignes, sans marqueur fiable
    # de fin de paragraphe - une <p> vide separatrice n'est PAS un signal
    # fiable, mesure sur le corpus). Le seul signal fiable est la ponctuation
    # terminale : une ligne qui ne se termine pas par .!?... est forcement la
    # continuation de la phrase en cours (coupure de mise en page, jamais de
    # vraie fin), donc bufferisee et fusionnee avec la ligne suivante jusqu'a
    # rencontrer une ponctuation terminale - sinon chaque ligne de ~15-20 mots
    # devient un <p> isole (illisible, surtout visible sur mobile ou le
    # rendu casse plus fort entre blocs qu'en desktop).
    # 'hdr' : le dernier paragraphe significatif etait un en-tete de verset (ou
    # sa suite) - un en-tete bold-only qui suit est la 2e/3e ligne du MEME
    # titre coupe par la mise en page ("...Loftiness of the" / "Branches"),
    # pas une nouvelle section. 'fr' : dans un bloc "Further Reading" (liste
    # bibliographique exclue) de l'entree courante - seules les figures
    # (images + legendes "Figure N") qui suivent y sont conservees, elles
    # appartiennent a cette entree. 'cap' : legende de figure en cours.
    #
    # 'art' : section "article" hors verset (apercu de chapitres, tableau,
    # chronologie...) en cours de lecture - conservee UNIQUEMENT si elle
    # contient au moins une image (sinon jetee comme avant), rattachee au
    # chapitre nomme dans son titre ("1 Nephi 11-14 - Overview" -> chapitre 11)
    # ou, sans nom de chapitre, au chapitre du prochain verset ('deferred').
    # 'zone_skip' : introduction (Title Page) et Celebrating the Restoration/
    # Easter Reflections, hors scope, jusqu'au prochain en-tete de verset.
    state = {'current_entry': None, 'buffer': None, 'hdr': False, 'fr': False, 'cap': False,
             'art': None, 'deferred': [], 'zone_skip': True}

    def flush_buffer():
        if state['buffer'] is not None and state['current_entry'] is not None:
            state['current_entry'].append(state['buffer'])
        state['buffer'] = None

    def commit_article():
        art = state['art']
        state['art'] = None
        if art is None or not art['has_img']:
            return
        title = JWW_WHITESPACE_RE.sub(' ', art['title']).strip()
        if title_is_table(title):
            # Tableau de noms Jarédites en une cellule par ligne (illisible
            # une fois recolle) : on ne garde que la phrase qui presente le
            # graphique de synthese et le graphique lui-meme.
            title = 'The Jaredite Kings in Both Orders'
            keep = [c for c in art['node'].children if getattr(c, 'name', None) == 'p'
                    and (c.find('img') or c.get_text(strip=True).startswith('The following graphic'))]
            art['node'].clear()
            for c in keep:
                art['node'].append(c)
        head = soup.new_tag('h4')
        head['class'] = 'student-manual-head'
        head.string = GUIDE2_DASH_RE.sub('-', title).replace(' - ', ' — ')
        art['node'].insert(0, head)
        m = JWW_BOOK_PREFIX_RE.match(title)
        cm = re.match(r'(\d+)', m.group(2)) if m else None
        if m and cm:
            get_chapter_section(m.group(1), int(cm.group(1))).append(art['node'])
            print(f"JWW article rattache a {m.group(1)} {cm.group(1)} : {title[:70]}")
        else:
            state['deferred'].append((title, art['node']))

    for p in soup.find_all('p'):
        children = [c for c in p.children if getattr(c, 'name', None) or (hasattr(c, 'strip') and c.strip())]
        is_bold_only = len(children) == 1 and getattr(children[0], 'name', None) == 'b'

        if is_bold_only:
            text = JWW_WHITESPACE_RE.sub(' ', children[0].get_text(' ', strip=True)).strip()
            if text.startswith('I Nephi '):
                text = '1 Nephi ' + text[len('I Nephi '):]
            if text.startswith('(') and text.endswith(')'):
                text = text[1:-1].strip()
            text = GUIDE2_DASH_RE.sub('-', text)

            if JWW_FURTHER_READING_RE.match(text):
                flush_buffer()
                state['hdr'] = False
                state['cap'] = False
                state['fr'] = state['current_entry'] is not None
                continue

            m = JWW_BOOK_PREFIX_RE.match(text)
            vm = VERSE_REF_RE.search(m.group(2)) if m else None
            if not m or ':' not in m.group(2) or not vm:
                if state['hdr'] and state['current_entry'] is not None:
                    if state['art'] is not None and not state['art']['body']:
                        state['art']['title'] += ' ' + text
                    continue
                flush_buffer()
                commit_article()
                state['current_entry'] = None
                state['fr'] = False
                state['cap'] = False
                state['hdr'] = False
                if not state['zone_skip']:
                    art_node = soup.new_tag('div')
                    art_node['class'] = 'guide-entry'
                    state['art'] = {'title': text, 'node': art_node, 'has_img': False, 'body': False}
                    state['current_entry'] = art_node
                    state['hdr'] = True
                continue
            state['hdr'] = True
            state['fr'] = False
            state['cap'] = False

            book_name = m.group(1)
            chap_num = int(vm.group(1))
            v_start = int(vm.group(2))
            v_end = int(vm.group(3)) if vm.group(3) else v_start
            section = get_chapter_section(book_name, chap_num)
            key = (book_name, chap_num)
            seen = seen_by_book_chapter.setdefault(key, {})
            seen[v_start] = seen.get(v_start, 0) + 1
            n = seen[v_start]
            anchor_id = f'v{v_start}' if n == 1 else f'v{v_start}-{n}'
            flush_buffer()
            commit_article()
            for art_title, art_node in state['deferred']:
                section.append(art_node)
                print(f"JWW article rattache a {book_name} {chap_num} (chapitre du verset suivant) : {art_title[:70]}")
            state['deferred'] = []
            state['zone_skip'] = False
            wrapper = soup.new_tag('div')
            wrapper['class'] = 'guide-entry'
            wrapper['id'] = anchor_id
            wrapper['data-verse-start'] = str(v_start)
            wrapper['data-verse-end'] = str(v_end)
            section.append(wrapper)
            state['current_entry'] = wrapper
            idx_key = (book_name, chap_num, v_start)
            if idx_key not in verse_index_by_name:
                verse_index_by_name[idx_key] = anchor_id
            continue

        if state['current_entry'] is None:
            continue
        body_text = JWW_WHITESPACE_RE.sub(' ', p.get_text(' ', strip=True)).strip()
        has_img = bool(p.find('img'))
        # Un <p> image seule n'a pas de texte - JWW_NOISE_RE matcherait '^$'
        # comme du bruit et JWW_TERMINAL_RE ne trouverait jamais de
        # ponctuation terminale, donc traitee a part : bufferisation
        # court-circuitee, ajoutee comme son propre <p> plutot que fondue
        # dans le flux de texte courant (rendu plus net, meme principe que
        # Verse by Verse/Manuel de l'eleve). Legende ("Figure 5 ...") gardee
        # telle quelle, simple paragraphe suivant - deja bufferisee/fusionnee
        # normalement comme n'importe quel texte de corps.
        if not body_text and not has_img:
            continue
        if body_text and JWW_NOISE_RE.match(body_text):
            continue
        if body_text == 'CELEBRATING THE RESTORATION':
            # Debut de la section hors-scope "Celebrating the Restoration" /
            # "Easter Reflections" (pied de page en majuscules) : plus aucune
            # entree courante, donc ses Further Reading/figures ne se
            # rattachent a rien jusqu'au prochain en-tete de verset.
            flush_buffer()
            commit_article()
            state['current_entry'] = None
            state['fr'] = False
            state['hdr'] = False
            state['zone_skip'] = True
            continue
        if state['fr'] and not has_img:
            # Bloc Further Reading : on ne garde que les legendes de figure
            # (ligne "Figure N ..." + ses lignes suivantes toutes en italique).
            if JWW_CAPTION_RE.match(body_text):
                state['cap'] = True
            elif not (state['cap'] and p.get_text(strip=True) == ''.join(i.get_text() for i in p.find_all('i')).strip()):
                state['cap'] = False
                flush_buffer()
                continue
        state['hdr'] = False
        if state['art'] is not None:
            state['art']['body'] = True
        node = p.extract()
        for a in node.find_all('a'):
            a.unwrap()
        if has_img:
            flush_buffer()
            for img in node.find_all('img'):
                # Hotlink impossible (source PDF/Calibre locale) - fichiers
                # redimensionnes/recompresses (poids original ~125 Ko/image,
                # PDF haute resolution jamais affichee a cette taille sur le
                # site) et copies dans jww-notes/images/, toujours en .jpg
                # (PNG source converti au redimensionnement).
                src = img.get('src')
                if src:
                    new_name = os.path.splitext(os.path.basename(src))[0] + '.jpg'
                    img['src'] = f'../../jww-notes/images/{new_name}'
                for attr in ('class', 'alt'):
                    if img.has_attr(attr):
                        del img[attr]
            state['current_entry'].append(node)
            if state['art'] is not None:
                state['art']['has_img'] = True
            continue
        if state['buffer'] is None:
            state['buffer'] = soup.new_tag('p')
        else:
            state['buffer'].append(' ')
        for child in list(node.children):
            state['buffer'].append(child.extract())
        if JWW_TERMINAL_RE.search(body_text):
            flush_buffer()
            state['cap'] = False

    flush_buffer()
    commit_article()
    for art_title, art_node in state['deferred']:
        print(f"ATTENTION: article JWW sans chapitre cible, ignore : {art_title[:70]}")

    return books_by_name, verse_index_by_name


def jww_section_content_html(section_tag):
    return section_tag.decode_contents()


# ---------------------------------------------------------------------------
# Volume 11 source : Book of Mormon Evidence (scripturecentral.org, API JSON)
# ---------------------------------------------------------------------------
#
# Contrairement aux guides precedents (un fichier HTML local exporte d'un
# ebook), la source ici est book-of-mormon-evidence-source/evidences.json -
# 415 articles "Evidence" recuperes via l'API JSON de scripturecentral.org
# (voir fetch_evidence_source.py), filtres a la publication sur
# volumeReferences=Book of Mormon. Chaque article peut citer des versets
# disperses sur PLUSIEURS livres/chapitres a la fois (contrairement aux
# guides precedents, localises a un seul chapitre par entree) - une meme
# entree apparait donc dupliquee sur chaque verset qu'elle cite, meme
# principe que les guides existants pousse plus loin.

EVIDENCE_BOOK_ORDER = [
    '1 Nephi', '2 Nephi', 'Jacob', 'Enos', 'Jarom', 'Omni', 'Words of Mormon',
    'Mosiah', 'Alma', 'Helaman', '3 Nephi', '4 Nephi', 'Mormon', 'Ether', 'Moroni',
]
EVIDENCE_CANONICAL_BOOKS = set(EVIDENCE_BOOK_ORDER)

EVIDENCE_CLAUSE_RE = re.compile(r'^(.*?)\s+(\d.*)$')
EVIDENCE_VERSE_RE = re.compile(r'^(\d+)(?:\s*[-–]\s*(\d+))?$')


def parse_evidence_scripture_reference(ref_text):
    """'1 Nephi 13:29; Alma 41:14-16' -> [('1 Nephi', 13, 29, 29), ('Alma', 41, 14, 16)].
    Un chapitre entier sans verset precis (ex. 'Moroni 2') donne (book, chap,
    None, None) - garde comme contenu de page mais sans signet (aucun verset
    a accrocher), meme convention que les survols de chapitre du volume
    Verse by Verse (guide3). Les references hors Livre de Mormon (Bible,
    D&C...) sont ignorees ICI SEULEMENT pour le signet - le corps de
    l'article les cite normalement en texte/lien, decision actee avec
    l'utilisateur plutot que d'exclure l'article entier."""
    results = []
    if not ref_text:
        return results
    for clause in ref_text.split(';'):
        clause = clause.strip()
        m = EVIDENCE_CLAUSE_RE.match(clause)
        if not m:
            continue
        book_name, rest = m.group(1).strip(), m.group(2).strip()
        if book_name not in EVIDENCE_CANONICAL_BOOKS:
            continue
        current_chapter = None
        for piece in rest.split(','):
            piece = piece.strip()
            if ':' in piece:
                chap_str, verse_str = piece.split(':', 1)
                if not chap_str.strip().isdigit():
                    continue
                current_chapter = int(chap_str.strip())
                vm = EVIDENCE_VERSE_RE.match(verse_str.strip())
                if vm:
                    vstart = int(vm.group(1))
                    vend = int(vm.group(2)) if vm.group(2) else vstart
                    results.append((book_name, current_chapter, vstart, vend))
            else:
                vm = EVIDENCE_VERSE_RE.match(piece)
                if not vm:
                    continue
                if current_chapter is not None:
                    vstart = int(vm.group(1))
                    vend = int(vm.group(2)) if vm.group(2) else vstart
                    results.append((book_name, current_chapter, vstart, vend))
                else:
                    results.append((book_name, int(vm.group(1)), None, None))
    return results


EVIDENCE_FOOTNOTE_ID_RE = re.compile(r'^(footnote|footnoteref)(\d+)$')
EVIDENCE_EMPTY_ANCHOR_RE = re.compile(r'^p\d+$')


def clean_evidence_body(body_html, entry_uid):
    """Parse le HTML de l'article et retourne un fragment pret a inserer.
    Deux nettoyages necessaires (aucun des guides precedents n'en avait
    besoin, source differente) :
    1. Les sections internes (Further Reading / Relevant Scriptures /
       Endnotes) utilisent class="accordion"/"accordion-content" cote
       scripturecentral.org - collision directe avec les memes classes deja
       utilisees par l'accordeon volume>livre>chapitre de CE site (CSS
       max-height:0 par defaut, .show ajoute uniquement par le clic sur
       .accordion-button) : sans ce retrait, ces sections s'afficheraient
       repliees a zero hauteur en permanence.
    2. Les ancres de notes (id="footnoteN"/"footnoterefN") sont uniques par
       ARTICLE cote source, mais une meme page de chapitre peut afficher
       plusieurs entrees (articles differents, ou le meme article cite sur
       plusieurs plages du meme chapitre) - suffixees par entry_uid pour
       rester uniques sur la page assemblee.
    """
    frag = BeautifulSoup(body_html, 'html.parser')
    for tag in frag.find_all(class_='accordion'):
        del tag['class']
    for tag in frag.find_all(class_='accordion-content'):
        del tag['class']
    for a in frag.find_all('a', id=EVIDENCE_EMPTY_ANCHOR_RE):
        if not a.get_text(strip=True) and not a.get('href'):
            a.decompose()
    # Ancre orpheline vue sur au moins un article (Evidence #198) : un
    # <div id="edn1"></div> vide juste avant le vrai
    # <div id="edn1">...Endnotes...</div> - doublon d'id jamais reference
    # (aucun href="#edn1" nulle part), probable reliquat d'edition cote
    # source. Un <div> completement vide n'est jamais du contenu utile,
    # retire quel que soit son id.
    for div in frag.find_all('div', id=True):
        if not div.contents:
            div.decompose()
    # Certains articles source ont des id="" litteraux sur leurs <li> de
    # note (bug d'origine cote scripturecentral.org, ex. Evidence #187) -
    # retire plutot que de laisser plusieurs elements partager le meme id
    # vide sur la page assemblee (HTML invalide, sans impact fonctionnel
    # puisque rien ne pointe vers ces ancres, mais autant nettoyer).
    for tag in frag.find_all(id=''):
        del tag['id']
    # Un meme article peut citer la meme note deux fois dans son propre
    # texte (id="footnoterefN" duplique cote source, ex. Evidence #73) -
    # seule la PREMIERE occurrence garde l'id brut+prefixe (ce que le lien
    # "retour au texte" de la liste de notes cible naturellement) ; les
    # occurrences suivantes recoivent un suffixe pour rester uniques sur la
    # page assemblee - rien ne pointe specifiquement vers elles, aucune
    # perte fonctionnelle.
    seen_source_ids = {}
    for tag in frag.find_all(id=EVIDENCE_FOOTNOTE_ID_RE):
        m = EVIDENCE_FOOTNOTE_ID_RE.match(tag['id'])
        n = seen_source_ids[tag['id']] = seen_source_ids.get(tag['id'], 0) + 1
        suffix = '' if n == 1 else f'_dup{n}'
        tag['id'] = f'{m.group(1)}_{entry_uid}_{m.group(2)}{suffix}'
    for a in frag.find_all('a', href=re.compile(r'^#footnote')):
        m = EVIDENCE_FOOTNOTE_ID_RE.match(a['href'][1:])
        if m:
            a['href'] = f'#{m.group(1)}_{entry_uid}_{m.group(2)}'
    return frag


def parse_evidence_source(path):
    with open(path, 'r', encoding='utf-8') as file:
        items = json.load(file)

    books_by_name = {}
    verse_index_by_name = {}
    seen_by_book_chapter = {}
    scratch_soup = BeautifulSoup('', 'html.parser')

    def get_chapter_section(book_name, chap_num):
        chapters = books_by_name.setdefault(book_name, {})
        if chap_num not in chapters:
            chapters[chap_num] = {'title': f'{book_name} {chap_num}', 'section': scratch_soup.new_tag('div')}
        return chapters[chap_num]['section']

    for item in items:
        refs = parse_evidence_scripture_reference(item.get('scriptureReference', ''))
        if not refs:
            continue

        # Un article peut citer des dizaines de versets a la fois - dupliquer
        # son corps complet (notes, Further Reading, Relevant Scriptures) sur
        # chacun gonflait certaines pages a plus d'1 Mo (mesure : 1 Ne 1 a
        # 1,36 Mo avant ce fix). Seule la PREMIERE occurrence (le premier
        # verset cite qui a un numero de verset precis - une citation de
        # chapitre entier n'a pas d'ancre a offrir en lien) affiche le
        # contenu integral ; les occurrences suivantes n'affichent que
        # titre+resume+un lien vers cette premiere occurrence.
        primary_idx = next((i for i, r in enumerate(refs) if r[2] is not None), 0)

        occurrence_anchors = []
        for book_name, chap_num, vstart, vend in refs:
            if vstart is None:
                occurrence_anchors.append(None)
                continue
            key = (book_name, chap_num)
            seen = seen_by_book_chapter.setdefault(key, {})
            seen[vstart] = seen.get(vstart, 0) + 1
            n = seen[vstart]
            anchor_id = f'v{vstart}' if n == 1 else f'v{vstart}-{n}'
            occurrence_anchors.append(anchor_id)
            idx_key = (book_name, chap_num, vstart)
            if idx_key not in verse_index_by_name:
                verse_index_by_name[idx_key] = anchor_id

        primary_book, primary_chap = refs[primary_idx][0], refs[primary_idx][1]
        primary_book_idx = EVIDENCE_BOOK_ORDER.index(primary_book) + 1
        primary_anchor = occurrence_anchors[primary_idx]
        primary_href = f'chapter_{primary_book_idx}_{primary_chap}.html'
        if primary_anchor is not None:
            primary_href += f'#{primary_anchor}'

        for occ, (book_name, chap_num, vstart, vend) in enumerate(refs):
            wrapper = scratch_soup.new_tag('div')
            wrapper['class'] = 'guide-entry'

            head = scratch_soup.new_tag('h4')
            head['class'] = 'evidence-head'
            head.string = f"Evidence #{item['number']}: {item['title']}"
            wrapper.append(head)

            if item.get('summary'):
                abstract = scratch_soup.new_tag('p')
                abstract['class'] = 'evidence-abstract'
                em = scratch_soup.new_tag('em')
                em.string = item['summary']
                abstract.append(em)
                wrapper.append(abstract)

            if occ == primary_idx:
                entry_uid = f"e{item['number']}"
                frag = clean_evidence_body(item['body'], entry_uid)
                for child in list(frag.contents):
                    wrapper.append(child.extract())
            else:
                link_p = scratch_soup.new_tag('p')
                link_a = scratch_soup.new_tag('a', href=primary_href)
                link_a.string = "Voir l'article complet (sources et notes) ->"
                link_a['class'] = 'evidence-see-full'
                link_p.append(link_a)
                wrapper.append(link_p)

            anchor_id = occurrence_anchors[occ]
            if anchor_id is not None:
                wrapper['id'] = anchor_id
                wrapper['data-verse-start'] = str(vstart)
                wrapper['data-verse-end'] = str(vend)

            get_chapter_section(book_name, chap_num).append(wrapper)

    return books_by_name, verse_index_by_name


def evidence_section_content_html(section_tag):
    return section_tag.decode_contents()


# ---------------------------------------------------------------------------
# Volume 12 source : Book of Mormon Minute (Brant A. Gardner, 4 volumes,
# scripturecentral.org API JSON) - book-of-mormon-minute-source/chapters.json
# ---------------------------------------------------------------------------
#
# Contrairement a Book of Mormon Evidence (volume precedent, citations
# dispersees sur plusieurs chapitres), ce commentaire est verset par verset
# et localise a UN SEUL chapitre par page source (comme guide/guide2/guide3)
# - aucun probleme de duplication/poids a gerer ici. Complication propre a
# cette source : les 4 volumes utilisent DEUX gabarits HTML differents
# (verifie avant de coder) - volume 1 marque chaque section par un <h2>
# "Episode N: 1 Nephi 1:1", volumes 2-4 par un <h3> de theme suivi d'un <h4>
# "Jacob 1:1-4" contenant la vraie reference. Plutot que coder un cas par
# gabarit, un seul mecanisme generique : n'importe quel titre (h1-h6) dont le
# texte contient une reference exploitable devient une frontiere de nouvelle
# entree ; tout titre qui n'en contient pas (titre de chapitre redondant,
# "Comments", theme de section) est conserve comme sous-titre visuel a
# l'interieur de l'entree courante plutot que rejete.

BOMM_DASH = '[-–—\xad]'
# Certains titres source concatenent un trait d'union invisible (&shy;,
# U+00AD - reste du copier-coller d'origine, jamais affiche) ET un vrai
# tiret cadratin l'un derriere l'autre ("7\xad-10") - + (au lieu de ?) pour
# avaler toute la sequence, sinon la fin de plage (vend) echoue et retombe
# sur vstart, faussant a la fois la plage retiree ci-dessous et le texte
# francais complet inclus au Copier/Partager.
BOMM_FULL_REF_RE = re.compile(
    r'(' + '|'.join(re.escape(b) for b in EVIDENCE_BOOK_ORDER) + r')\s+(\d+)\s*:\s*(\d+)\s*' + BOMM_DASH + r'*\s*(\d+)?'
)
BOMM_BARE_COLON_RE = re.compile(r'(?<!\d)(\d+)\s*:\s*(\d+)\s*' + BOMM_DASH + r'*\s*(\d+)?')
BOMM_BARE_NUM_RE = re.compile(r'^\s*(\d+)\s*' + BOMM_DASH + r'*\s*(\d+)?\s*(?:Part\s*\d+)?\s*$', re.IGNORECASE)
BOMM_EPISODE_PREFIX_RE = re.compile(r'^Episode\s+\d+\s*:\s*', re.IGNORECASE)
BOMM_HEADING_RE = re.compile(r'^h[1-6]$')
BOMM_VERSE_LEAD_RE = re.compile(r'^(\d+)\s+[A-Z]')


def parse_bomm_title_book_chapter(title):
    """'1 Nephi 4' -> ('1 Nephi', 4) - donne le livre/chapitre par defaut
    d'une page, utilise quand un titre de section ne cite qu'un numero de
    verset nu, sans repeter le livre/chapitre (rare, verifie : 1 seul cas
    sur tout le corpus, 'Episode 41: 35-38' dans 1 Nephi 4)."""
    for book in EVIDENCE_BOOK_ORDER:
        if title.startswith(book + ' '):
            tail = title[len(book):].strip()
            if tail.isdigit():
                return book, int(tail)
    return None, None


def parse_bomm_heading_ref(text, page_book, page_chap):
    core = BOMM_EPISODE_PREFIX_RE.sub('', text).strip()
    m = BOMM_FULL_REF_RE.search(core)
    if m:
        vstart = int(m.group(3))
        vend = int(m.group(4)) if m.group(4) else vstart
        return m.group(1), int(m.group(2)), vstart, vend
    m = BOMM_BARE_COLON_RE.search(core)
    if m:
        vstart = int(m.group(2))
        vend = int(m.group(3)) if m.group(3) else vstart
        return page_book, int(m.group(1)), vstart, vend
    m = BOMM_BARE_NUM_RE.match(core)
    if m:
        vstart = int(m.group(1))
        vend = int(m.group(2)) if m.group(2) else vstart
        return page_book, page_chap, vstart, vend
    return None


def parse_bomm_source(path):
    with open(path, 'r', encoding='utf-8') as file:
        items = json.load(file)

    books_by_name = {}
    verse_index_by_name = {}
    seen_by_book_chapter = {}
    scratch_soup = BeautifulSoup('', 'html.parser')

    def get_chapter_section(book_name, chap_num):
        chapters = books_by_name.setdefault(book_name, {})
        if chap_num not in chapters:
            chapters[chap_num] = {'title': f'{book_name} {chap_num}', 'section': scratch_soup.new_tag('div')}
        return chapters[chap_num]['section']

    for item in items:
        page_book, page_chap = parse_bomm_title_book_chapter(item['title'])
        if page_book is None:
            continue
        frag = BeautifulSoup(item['additionalText'], 'html.parser')
        for empty_fn in frag.find_all('ul', class_='footnotes'):
            if not empty_fn.get_text(strip=True):
                empty_fn.decompose()
        # Chaque entree cite le(s) verset(s) en clair dans un <blockquote>
        # (texte anglais) - deja affiche en francais juste au-dessus via le
        # signet, ET re-prefixe en francais au Copier/Partager
        # (data-verse-text, mecanisme generique de write_guide_volume) :
        # sans ce retrait, le verset apparaissait deux fois dans le texte
        # partage. Meme raisonnement que le retrait de p.verse sur guide2.
        for bq in frag.find_all('blockquote'):
            bq.decompose()
        section = get_chapter_section(page_book, page_chap)

        state = {'entry': None, 'ref': None}

        def finalize():
            entry, ref = state['entry'], state['ref']
            if entry is None:
                return
            if not entry.contents:
                state['entry'] = None
                state['ref'] = None
                return
            if ref is not None:
                book, chap, vstart, vend = ref
                key = (book, chap)
                seen = seen_by_book_chapter.setdefault(key, {})
                seen[vstart] = seen.get(vstart, 0) + 1
                n = seen[vstart]
                anchor_id = f'v{vstart}' if n == 1 else f'v{vstart}-{n}'
                entry['id'] = anchor_id
                entry['data-verse-start'] = str(vstart)
                entry['data-verse-end'] = str(vend)
                idx_key = (book, chap, vstart)
                if idx_key not in verse_index_by_name:
                    verse_index_by_name[idx_key] = anchor_id
            section.append(entry)
            state['entry'] = None
            state['ref'] = None

        for el in list(frag.contents):
            is_heading = getattr(el, 'name', None) and BOMM_HEADING_RE.match(el.name)
            if is_heading:
                text = el.get_text(' ', strip=True)
                ref = parse_bomm_heading_ref(text, page_book, page_chap)
                if ref is not None:
                    finalize()
                    wrapper = scratch_soup.new_tag('div')
                    wrapper['class'] = 'guide-entry'
                    state['entry'] = wrapper
                    state['ref'] = ref
                    continue
                if text == item['title']:
                    continue
            if state['entry'] is None:
                wrapper = scratch_soup.new_tag('div')
                wrapper['class'] = 'guide-entry'
                state['entry'] = wrapper
                state['ref'] = None
            # Volume 1 (gabarit <h2> "Episode N:") ne met PAS le verset cite
            # dans un <blockquote> comme les volumes 2-4, mais dans un <p>
            # ordinaire commencant par son numero ("1 I, Nephi, having been
            # born...") - meme doublon avec le francais que les blockquote
            # deja retires ci-dessus. Retrait inconditionnel (pas de
            # verification contre vstart-vend de l'entree) : verifie sur le
            # corpus complet qu'un paragraphe de commentaire ne commence
            # jamais par un chiffre suivi d'une majuscule dans cette source,
            # et la plage declaree dans certains titres est elle-meme
            # incomplete (ex. "Episode 70: 1 Nephi 9:1" couvre en realite
            # les versets 1 ET 2) - se fier au numero de verset plutot qu'a
            # la plage annoncee evite ces faux negatifs.
            if getattr(el, 'name', None) == 'p':
                lead = BOMM_VERSE_LEAD_RE.match(el.get_text(' ', strip=True))
                if lead:
                    el.extract()
                    continue
            state['entry'].append(el.extract())

        finalize()

    return books_by_name, verse_index_by_name


def bomm_section_content_html(section_tag):
    return section_tag.decode_contents()


# ---------------------------------------------------------------------------
# Rendu HTML generique (accordeon volume > livre > grille de chapitres)
# ---------------------------------------------------------------------------

def render_volume_block(title, books, chapter_href, book_title_fn=book_display_title, chapter_title_fn=chapter_display_title, cover=None):
    """books: liste de {'book_title', 'chapters': [...]} ; chapter_href(book_idx, chap_idx, chapter) -> url.
    book_title_fn/chapter_title_fn permettent au volume tahitien de passer
    book_display_title_tah/chapter_display_title_tah plutot que les
    versions francaises par defaut.
    cover (optionnel) : {'src': url_relative, 'class': classe_css_optionnelle} - affiche une
    couverture de livre a gauche du titre (style etagere Google Play Livres) sur le
    volume-toggle. Sans cover, rendu texte-seul inchange (page Conference analogy)."""
    if cover:
        toggle_inner = f'''<img class="volume-cover{(' ' + cover['class']) if cover.get('class') else ''}" src="{cover['src']}" alt="" aria-hidden="true">
                <span class="volume-title">{title}</span>
                <span class="chevron" aria-hidden="true"></span>'''
    else:
        toggle_inner = f'''<span class="chevron" aria-hidden="true"></span>
                {title}'''
    html = f'''
        <div class="volume">
            <button class="volume-toggle" type="button" aria-expanded="false">
                {toggle_inner}
            </button>
            <div class="volume-content">
                <div class="accordion">
'''
    for book_idx, book in enumerate(books, 1):
        html += f'''
                    <div class="accordion-item">
                        <button class="accordion-button" type="button" aria-expanded="false">
                            <span class="chevron" aria-hidden="true"></span>
                            {book_title_fn(book["book_title"])}
                        </button>
                        <div class="accordion-content">
                            <div class="chapter-grid">
'''
        for chap_idx, chapter in enumerate(book['chapters'], 1):
            chap_num = chapter.get('chapter_num', chap_idx)
            href = chapter_href(book_idx, chap_num, chapter)
            html += f'<a class="chapter-link" href="{href}" title="{chapter_title_fn(book["book_title"], chapter["title"])}">{chap_num}</a>'
        html += '''
                            </div>
                        </div>
                    </div>
'''
    html += '''
                </div>
            </div>
        </div>
'''
    return html


PAGE_HEAD = f'''
<!DOCTYPE html>
<html lang="{{lang}}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="light dark">
    <meta name="theme-color" content="#f5f6f8" media="(prefers-color-scheme: light)">
    <meta name="theme-color" content="#15171c" media="(prefers-color-scheme: dark)">
    <link rel="manifest" href="{SITE_BASE}/manifest.json">
    <link rel="icon" href="{SITE_BASE}/icons/icon-192.png" type="image/png">
    <link rel="apple-touch-icon" href="{SITE_BASE}/icons/apple-touch-icon.png">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-title" content="{SITE_NAME}">
    <title>{{title}}</title>
    <link rel="stylesheet" href="{{styles_href}}">
    <script src="{{script_href}}"></script>
</head>
<body>
    <div class="page">
        <div class="page-controls">
            <div class="more-menu">
                <button class="more-menu-toggle" type="button" aria-label="Options" title="Options" aria-haspopup="true" aria-expanded="false"><svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="2"></circle><circle cx="12" cy="12" r="2"></circle><circle cx="19" cy="12" r="2"></circle></svg></button>
                <div class="more-menu-popover" id="more-menu-popover" role="menu" hidden>
                    <button type="button" class="menu-row theme-menu-row" role="menuitemcheckbox" aria-checked="false">
                        <span class="menu-row-icon" aria-hidden="true">\U0001F319</span>
                        <span class="menu-row-label">Mode sombre</span>
                        <span class="menu-row-switch" aria-hidden="true"></span>
                    </button>
                    {{extra_controls}}
                </div>
            </div>
        </div>
'''

PAGE_TAIL = '''
    </div>
</body>
</html>
'''

TEXT_SIZE_CONTROL = '''
                    <div class="menu-row text-size-row">
                        <span class="menu-row-icon" aria-hidden="true">Aa</span>
                        <span class="menu-row-label">Taille du texte</span>
                        <div class="text-size-stepper">
                            <button type="button" class="text-size-step" data-dir="-1" aria-label="Reduire la taille du texte" title="Reduire">&#8722;</button>
                            <button type="button" class="text-size-step" data-dir="1" aria-label="Agrandir la taille du texte" title="Agrandir">+</button>
                        </div>
                    </div>
'''

# Defilement automatique (pages de chapitre LdM FR/TAH + pages des guides
# d'etude) : apres 2 essais avec un element visuel (bouton flottant
# toujours visible, puis bouton demarre depuis le menu de chaque page) tous
# deux juges genants/redondants par l'utilisateur, version finale
# entierement gestuelle - AUCUN bouton ni header nulle part. Reglage
# global unique (localStorage), avec un SEUL interrupteur marche/arret -
# ajoute uniquement au menu "..." de la page Bibliotheque (index.html,
# cf. toc_reset_controls), jamais repete dans le menu de chaque page de
# lecture. Une fois active, s'applique automatiquement a toute page de
# lecture ouverte/rechargee (verifie en JS via localStorage, cf.
# setupAutoScrollReading) - gestes sur l'ecran : tap a 2 doigts (tap
# simultane, pas un appui prolonge) bascule demarrer/pause dans les deux
# sens ; tap a 1 doigt ne demarre plus rien, reste dedie au changement de
# vitesse pendant que ca defile deja. Tap-to-translate desactive en
# parallele. Switch modelise sur .theme-menu-row (meme structure
# menu-row-switch), pas AUTO_SCROLL_BUTTON_HTML (supprime, plus de bouton).
AUTO_SCROLL_MENU_ROW = '''
                    <button type="button" class="menu-row auto-scroll-menu-row" role="menuitemcheckbox" aria-checked="false">
                        <span class="menu-row-icon" aria-hidden="true">&#9654;</span>
                        <span class="menu-row-label">Defilement automatique</span>
                        <span class="menu-row-switch" aria-hidden="true"></span>
                    </button>
'''

# Icone de signet partagee par les liens de signet (colores par type via
# CSS, cf. .bookmark-guide/.bookmark-guide2) et leur controle
# activer/desactiver - un futur type de signet (nouveau volume) reutilise
# ces memes fonctions, juste une nouvelle couleur CSS et une ligne ajoutee a
# BOOKMARK_FILTER_ROWS ci-dessous. Regroupes en lignes de menu (.menu-row)
# dans le popover unique "..." (.more-menu-popover, avec taille du texte et
# theme) plutot qu'un bouton par couleur affiche en permanence - evite tout
# chevauchement avec le titre au fil des futurs ajouts, l'entete ne grossit
# jamais.
ICON_BOOKMARK = ('<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" '
                  'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
                  'stroke-linejoin="round"><path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z">'
                  '</path></svg>')


def bookmark_link(href, type_key, label, bid):
    # bid : identifiant unique de CETTE instance de signet (verset+type),
    # sert de cle localStorage pour l'appui prolonge 1s qui l'epingle en
    # pleine couleur - independant des autres signets, meme de meme type
    # (cf. setupBookmarkLongPress cote JS).
    return (f' <a class="bookmark bookmark-{type_key}" href="{href}" '
            f'data-bookmark-id="{bid}" '
            f'title="{label}" aria-label="{label}">{ICON_BOOKMARK}</a>')


def bookmark_filter_row(type_key, label):
    return (f'<button type="button" class="menu-row" data-bookmark-key="{type_key}" '
            f'role="menuitemcheckbox" aria-checked="true">'
            f'<span class="menu-row-icon bookmark-{type_key}">{ICON_BOOKMARK}</span>'
            f'<span class="menu-row-label">{label}</span>'
            f'<span class="menu-row-switch" aria-hidden="true"></span>'
            f'</button>')


# Labels affiches des 7 signets - source unique reutilisee pour le popover
# de filtre ET pour le libelle du guide dans "Continuer" (JS, voir
# GUIDE_LABELS_JSON plus bas) afin de ne jamais desynchroniser les deux.
GUIDE_BOOKMARK_LABELS = {
    'guide': "Gospel Doctrine",
    'guide2': "Start to Finish",
    'guide3': "Verse by Verse",
    'guide5': "Manuel de l'élève",
    'guide6': "ScripturePlus",
    'guide7': "BOM Evidence",
    'guide8': "BOM Minute",
}

# Variable CSS --guideN-color de chaque volume (guide -> guide1, les autres
# correspondent directement a leur numero) - utilisee en style inline sur le
# <h1> de chaque page de guide (couleur du ruban), JAMAIS via la classe
# .bookmark-{volume_key} : cette classe sert aussi au filtre de signets
# (html[data-hide-bookmark-X] .bookmark-X { display:none }) - un <h1>
# portant cette classe disparaitrait si l'utilisateur desactive CE guide
# dans le filtre, sur sa propre page.
GUIDE_COLOR_VAR = {k: ('guide1-color' if k == 'guide' else k + '-color') for k in GUIDE_BOOKMARK_LABELS}

BOOKMARK_FILTER_ROWS = ''.join(
    bookmark_filter_row(key, label) for key, label in GUIDE_BOOKMARK_LABELS.items()
)

BOOKMARK_FILTER_CONTROL = BOOKMARK_FILTER_ROWS

# Boutons d'accueil uniquement (popover "..." de la page d'accueil) - un
# bouton par volume PORTANT le badge %/temps (francais - qui inclut deja le
# temps des guides, meme bucket - et tahitien), pas de bouton pour les
# guides individuels ni Conference generale analogie (pas de % chez eux, sur
# demande explicite : "seul c'est deux sont suivi"). Efface UNIQUEMENT le
# temps de lecture cumule (bukaAMoromona:readingTime) du bucket concerne,
# jamais la position/% (bukaAMoromona:reading). Libelle court (FR/TAH,
# memes abreviations que le prefixe deja affiche sur "Continuer") pour
# tenir sans troncature dans le popover de 220px - suffixe uniquement si
# les deux boutons coexistent (SITE_TAHITIEN), sinon ambigu sur un site a
# un seul volume comme tematauira.
def reset_time_row(volume_key, label):
    return f'''
                    <button type="button" class="menu-row reset-time-row" data-reset-volume="{volume_key}" role="menuitem">
                        <span class="menu-row-icon" aria-hidden="true">🔄</span>
                        <span class="menu-row-label">{label}</span>
                    </button>
'''

CHAPTER_NAV = '''
    <nav>
        {prev_link}
        {next_link}
        <a class="chapter-home-link" href="{index_href}">Accueil</a>
    </nav>
    <script>
    (function() {{
        if (!window.history || !window.history.pushState) return;
        // Empeche le navigateur de restaurer nativement le scroll (souvent
        // remis a 0) quand on revient sur l'entree d'historique ci-dessous -
        // sinon la sauvegarde de position (pagehide) lit "haut de page" au
        // moment du swipe-retour et ecrase la vraie position de lecture.
        if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
        history.pushState({{backToToc: true}}, '', location.href);
        window.addEventListener('popstate', function() {{
            // Le mode Traduction plein ecran (tap sur un numero de verset
            // tahitien) pousse lui-meme une entree d'historique a
            // l'ouverture - un geste retour doit d'abord le fermer plutot
            // que de quitter le chapitre. closeTranslationOverlay() n'existe
            // que sur les pages tahitiennes et ne renvoie true que si une
            // overlay etait effectivement ouverte.
            if (window.closeTranslationOverlay && window.closeTranslationOverlay()) {{
                history.pushState({{backToToc: true}}, '', location.href);
                return;
            }}
            location.replace('{index_href}');
        }});
    }})();
    </script>
'''


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True) if os.path.dirname(path) else None
    with open(path, 'w', encoding='utf-8') as file:
        file.write(content)


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------

bom_book_data = parse_bom_source('livre_de_mormon.html')

# Le resume du 1er chapitre de CHAQUE livre n'existe jamais dans la source
# comme un div.introduction distinct (seul le synopsis du livre entier
# precede le tout premier h1 d'un livre, sans balise dediee au chapitre 1
# lui-meme) - impossible a extraire via parse_bom_source. Complete a la main
# avec le vrai texte officiel (churchofjesuschrist.org, verifie chapitre par
# chapitre), dans l'ordre des 15 livres du Livre de Mormon.
FIRST_CHAPTER_SUMMARY = [
    {
        'francais': "Néphi commence les annales de son peuple — Léhi voit en vision une colonne de feu et lit dans un livre de prophéties — Il loue Dieu, prédit la venue du Messie et prophétise la destruction de Jérusalem — Il est persécuté par les Juifs. Vers 600 av. J.-C.",
        'tahitien': "’Ua ha’amata Nephi i te pāpa’a parau o tōna mau ta’ata—’Ua ’ite ’o Lehi i roto i te hō’ē ’ōrama i te hō’ē pou auahi ’e ’ua tai’o ’oia mai roto mai i te hō’ē buka nō te tohu—’Ua ’ārue ’oia i te Atua, ’ua fa’a’ite ātea ’oia i te taera’a mai o te Mesia, ’e ’ua tohu ’oia nō ni’a i te ha’amoura’a o Ierusalema—’Ua hāmani-’ino-hia ’oia e te mau ’āti Iuda. Fātata 600 H.M.",
    },
    {
        'francais': "Léhi prophétise concernant un pays de liberté — Sa postérité sera dispersée et frappée si elle rejette le Saint d’Israël — Il exhorte ses fils à revêtir l’armure de la justice. Vers 588–570 av. J.-C.",
        'tahitien': "’Ua tohu Lehi nō ni’a i te hō’ē fenua ti’amā—E ha’apurarahia ’e e ha’amouhia tōna hua’ai mai te mea e pāto’i rātou i Tei Mo’a i ’Īserā’ela ra—’Ua a’o ’oia i tāna nā tamaiti ’ia ’ahu i te ha’ana tama’i o te parauti’a. Fātata 588–570 H.M.",
    },
    {
        'francais': "Jacob et Joseph cherchent à persuader les hommes de croire au Christ et de garder ses commandements — Mort de Néphi — La méchanceté règne chez les Néphites. Vers 544–421 av. J.-C.",
        'tahitien': "’Ua tītau Iakoba ’e Iosepha ’ia fa’aitoito i te mau ta’ata ’ia ti’aturi i te Mesia ’e ’ia ha’apa’o i tāna mau fa’auera’a—’Ua pohe Nephi—’Ua vai tāmau noa te ’ohipa ’ī’ino i rotopū i te mau ’āti Nephi. Fātata 544–421 H.M.",
    },
    {
        'francais': "Énos prie avec ferveur et obtient le pardon de ses péchés — La voix du Seigneur parvient à son esprit, promettant le salut pour les Lamanites à une époque future — Les Néphites cherchent à ramener les Lamanites — Énos se réjouit de son Rédempteur. Vers 420 av. J.-C.",
        'tahitien': "’Ua pure ’ū’ana Enosa ’e ’ua fāri’i ’oia i te ha’amatarara’a nō tāna ra mau hara—’Ua tae mai ra te reo o te Fatu i roto i tōna ferurira’a, ma te fafau mai i te fa’aorara’a nō te mau ’āti Lamana i te mau mahana i mua nei—’Ua tītau te mau ’āti Nephi ’ia fa’aho’ihia mai te mau ’āti Lamana—’Ua ’oa’oa Enosa i tōna ra Tāra’ehara. Fātata 420 H.M.",
    },
    {
        'francais': "Les Néphites gardent la loi de Moïse, espèrent en la venue du Christ et prospèrent dans le pays — Beaucoup de prophètes travaillent à garder le peuple sur le chemin de la vérité. Vers 399–361 av. J.-C.",
        'tahitien': "’Ua ha’apa’o te mau ’āti Nephi i te ture a Mose, ’ua tīa’i rātou i te taera’a mai o te Mesia, ’e ’ua manuia rātou i ni’a i te fenua nei—’Ua rave itoito te mau peropheta i te ’ohipa nō te tāpe’a i te mau ta’ata i ni’a i te ’ē’a nō te parau mau. Fātata 399–361 H.M.",
    },
    {
        'francais': "Omni, Amaron, Chémish, Abinadom et Amaléki gardent, tour à tour, les annales — Mosiah découvre le peuple de Zarahemla, qui vint de Jérusalem du temps de Sédécias — Mosiah devient son roi — Les descendants de Mulek à Zarahemla avaient découvert Coriantumr, dernier des Jarédites — Le roi Benjamin succède à Mosiah — Les hommes doivent faire offrande de leur âme au Christ. Vers 323–130 av. J.-C.",
        'tahitien': "’Ua ha’apa’o tāta’itahi teie mau ta’ata i te mau pāpa’a parau, Omoni, Amarona, Kemisa, Abinadoma, ’e Amaleki—’Ua ’ite Mosia i te mau ta’ata o Zarahemela, ’o tei haere mai mai Ierusalema mai i te ’anotau o Zedekia—’Ua fa’arirohia ’o Mosia ’ei ari’i nō rātou—’Ua ’ite atu te mau hua’ai o Muleka i Zarahemela ia Korianetumera, te ta’ata hope’a nō te mau ’āti Iareda—’Ua mono te ari’i Beniamina ia Mosia—E mea ti’a i te ta’ata ’ia pūpū i tō rātou vārua ’ei ō i te Mesia. Fātata 323–130 H.M.",
    },
    {
        'francais': "Mormon abrège les grandes plaques de Néphi — Il annexe les petites plaques aux autres — Le roi Benjamin fait régner la paix dans le pays. Vers 385 apr. J.-C.",
        'tahitien': "’Ua ha’apoto Moromona i te mau ’api rahi a Nephi—’Ua tu’u ’oia i te mau ’api hu’a i pīha’i iho i te tahi atu mau ’api—’Ua fa’atupu te ari’i Beniamina i te hau i ni’a i te fenua. Fātata 385 M.M.",
    },
    {
        'francais': "Le roi Benjamin enseigne à ses fils la langue et les prophéties de leurs pères — Leur religion et leur civilisation ont été préservées grâce aux annales tenues sur les diverses plaques — Mosiah est choisi comme roi et reçoit la garde des annales et d’autres choses. Vers 130–124 av. J.-C.",
        'tahitien': "’Ua ha’api’i te ari’i Beniamina i tāna mau tamari’i tamāroa i te reo ’e te mau tohura’a a tō rātou ra mau metua—’Ua fa’ahereherehia tā rātou ha’apa’ora’a e tā rātou peu maitata’i nō te mea ’ua ha’apa’ohia tā rātou mau pāpa’a parau i ni’a i te mau ’api huru rau—’Ua mā’itihia Mosia ’ei ari’i ’e ’ei ta’ata ha’apa’o nō te mau pāpa’a parau e te tahi atu mau mea. Fātata 130–124 H.M.",
    },
    {
        'francais': "Néhor enseigne une fausse doctrine, fonde une Église, introduit les intrigues de prêtres et tue Gédéon — Il est exécuté pour ses crimes — Les intrigues de prêtres et les persécutions se répandent parmi le peuple — Les prêtres pourvoient à leur entretien personnel, le peuple prend soin des pauvres, et l’Église prospère. Vers 91–88 av. J.-C.",
        'tahitien': "Tē ha’api’i ra Nehora i te mau ha’api’ira’a hape, tē fa’ati’a ra i te hō’ē ’ēkālesia, tē ha’api’i ra i te mau ’ohipa ha’avare a te mau tahu’a, ’e ’ua taparahi ia Gideona—’Ua ha’apohehia Nehora nō tāna mau hara—’Ua parare te mau ’ohipa ha’avare a te mau tahu’a ’e te mau hāmani-’ino-ra’a i rotopū i te mau ta’ata—’Ua pāturu te mau tahu’a ia rātou iho, ’ua tauturu te mau ta’ata i te feiā veve, ’e ’ua tupu rahi te ’Ēkālesia. Fātata 91–88 H.M.",
    },
    {
        'francais': "Pahoran Ⅱ devient grand juge et est assassiné par Kishkumen — Pacumeni occupe le siège du jugement — Coriantumr conduit les armées lamanites, prend Zarahemla et tue Pacumeni — Moronihah bat les Lamanites, reprend Zarahemla, et Coriantumr est tué. Vers 52–50 av. J.-C.",
        'tahitien': "’Ua riro Pahorana piti ’ei ha’avā rahi ’e ’ua taparahihia ’oia e Kisakumena—’Ua ti’a atu Pakumeni i ni’a i te pārahira’a ha’avāra’a—’Ua arata’i atu Korianetumera i te mau nu’u fa’ehau ’āti Lamana, ’e ’ua haru ia Zarahemela, ’e ’ua taparahi ia Pakumeni—’Ua ha’avī Moroniha i te mau ’āti Lamana ’e ’ua haru fa’ahou mai ia Zarahemela, ’e ’ua taparahihia o Korianetumera. Fātata 52–50 H.M.",
    },
    {
        'francais': "Néphi, fils d’Hélaman, quitte le pays, et son fils Néphi tient les annales — Bien que les signes et les prodiges abondent, les méchants envisagent de tuer les justes — La nuit de la naissance du Christ arrive — Le signe est donné et une nouvelle étoile se lève — Les mensonges et les tromperies augmentent, et les brigands de Gadianton massacrent beaucoup de gens. Vers 1–4 apr. J.-C.",
        'tahitien': "’Ua reva atu o Nephi, te tamaiti a Helamana, i rāpae i te fenua, ’e ’ua ha’apa’o tāna tamaiti o Nephi i te mau pāpa’a parau—Noa atu te rahi o te mau tāpa’o ’e te mau ’ohipa ’ūmerehia, ’ua ’ōpua te feiā parauti’a ’ore ’ia taparahi i te feiā parauti’a—’Ua tae mai te pō nō te fānaura’a o te Mesia—’Ua hōro’ahia mai te tāpa’o, ’e ’ua hiti mai te hō’ē feti’a ’āpī—’Ua tupu rahi te mau ha’avare ’e te mau fa’ahemara’a, ’e ’ua taparahi te feiā ’eiā haru o Gadianetona i te mau ta’ata e rave rahi. Fātata 1–4 M.M.",
    },
    {
        'francais': "Les Néphites et les Lamanites sont tous convertis au Seigneur — Ils ont tout en commun, accomplissent des miracles et prospèrent dans le pays — Après deux siècles, des divisions, des abus, de fausses Églises et des persécutions apparaissent — Après trois cents ans, les Néphites et les Lamanites sont, les uns comme les autres, mauvais — Ammaron cache les annales sacrées. Vers 35–321 apr. J.-C.",
        'tahitien': "’Ua fa’afāriuhia mai te tā’āto’ara’a o te mau ’āti Nephi ’e te mau ’āti Lamana i te Fatu—’Ua ’āmui-tāhō’ē-hia tā rātou mau mea ato’a, ’ua rave rātou i te mau semeio, ’e ’ua manuia rātou i ni’a i te fenua—’ia hope nā tenetere e piti, ’ua tupu ihora te mau ’āmahamahara’a, te mau ’ohipa ’ī’ino, te mau ’ēkālesia ha’avare, ’e te mau hāmani-’ino-ra’a—’ia hope te toru hānere matahiti, ’ua riro te mau ’āti Nephi ’e te mau ’āti Lamana ’ei feiā parauti’a ’ore—’Ua huna Amarona i te mau pāpa’a parau mo’a. Fātata 35–321 M.M.",
    },
    {
        'francais': "Ammaron donne des instructions à Mormon concernant les annales sacrées — La guerre commence entre les Néphites et les Lamanites — Les trois Néphites sont retirés — La méchanceté, l’incrédulité, les sorcelleries et les sortilèges règnent. Vers 321–326 apr. J.-C.",
        'tahitien': "’Ua ha’api’i Amarona ia Moromona nō ni’a i te mau pāpa’a parau mo’a—’Ua ha’amata te ’arora’a i rotopū i te mau ’āti Nephi ’e te mau ’āti Lamana—’Ua rave-’ē-hia atu nā toru ’āti Nephi—’Ua vai noa te mau ’ohipa ’ī’ino, te ti’aturi ’ore, te mau ’ohipa tahutahu, ’e te ’ohipa diabolo. Fātata 321–326 M.M.",
    },
    {
        'francais': "Moroni abrège les écrits d’Éther — Généalogie d’Éther — La langue des Jarédites n’est pas confondue à la tour de Babel — Le Seigneur promet de les conduire dans un pays de choix et de faire d’eux une grande nation.",
        'tahitien': "’Ua ha’apoto Moroni i te mau pāpa’ira’a a Etera—’Ua fa’a’itehia mai te tuatāpapara’a tupuna o Etera—’Aita te reo o te mau ’āti Iareda i fa’ahuru-’ē-hia i te Pare i Babela—’Ua fafau te Fatu ’ia arata’i ia rātou i te hō’ē fenua maita’i roa ’e ’ia fa’ariro ia rātou ’ei nūna’a rahi.",
    },
    {
        'francais': "Moroni écrit pour le profit des Lamanites — Les Néphites qui ne veulent pas nier le Christ sont mis à mort. Vers 401–421 apr. J.-C.",
        'tahitien': "’Ua pāpa’i Moroni nō te maita’i o te mau ’āti Lamana—’Ua taparahihia te mau ’āti Nephi ’o tei ’ore i huna i te Mesia. Fātata 401–421 M.M.",
    },
]
for book_idx_fix, summary in enumerate(FIRST_CHAPTER_SUMMARY):
    bom_book_data[book_idx_fix]['chapters'][0]['introduction'] = summary
guide_intro_items, guide_books_by_name, guide_verse_index_by_name = parse_guide_source(
    'The_Book_of_Mormon_Study_Guide/The_Book_of_Mormon_Study_Guide.html'
)
guide2_books_by_name, guide2_verse_index_by_name = parse_guide2_source(
    'book-of-mormon-study-guide-2/index.html'
)
guide3_books_by_name, guide3_verse_index_by_name = parse_vv_source(
    'verse-by-verse-book-of-mormon/index.html'
)
guide5_books_by_name, guide5_verse_index_by_name = parse_student_manual_source(
    'book-of-mormon-student-manual'
)
guide6_books_by_name, guide6_verse_index_by_name = parse_jww_source('jww-notes/index.html')
guide7_books_by_name, guide7_verse_index_by_name = parse_evidence_source('book-of-mormon-evidence-source/evidences.json')
guide8_books_by_name, guide8_verse_index_by_name = parse_bomm_source('book-of-mormon-minute-source/chapters.json')

# (book_idx, chapter_num, verse_num) -> texte francais sans le numero de
# verset en tete - utilise pour prefixer le(s) verset(s) au Copier/Partager
# d'une entree du guide.
french_verse_text = {}
for book_idx, book in enumerate(bom_book_data, 1):
    for chap_idx, chapter in enumerate(book['chapters'], 1):
        for verse in chapter['verses']:
            verse_num, verse_text = split_verse_number(verse['francais'])
            if verse_num is not None:
                french_verse_text[(book_idx, chap_idx, verse_num)] = verse_text

# Associe chaque livre bilingue (par nom, via BOOK_NAME_MAP) a ses chapitres
# du guide, sous le meme book_idx que le Livre de Mormon (1..15). Un livre
# absent du guide (Words of Mormon) donne simplement une liste vide - pas
# d'erreur, juste aucun signet/aucune page pour ce livre-la.
guide_name_to_bom_idx = {
    BOOK_NAME_MAP.get(bom_book['book_title']): book_idx
    for book_idx, bom_book in enumerate(bom_book_data, 1)
}

guide_chapters_by_bom_idx = {}   # book_idx -> {chapter_num: {'title','section'}}
for book_idx, bom_book in enumerate(bom_book_data, 1):
    guide_name = BOOK_NAME_MAP.get(bom_book['book_title'])
    guide_chapters = guide_books_by_name.get(guide_name, {})
    guide_chapters_by_bom_idx[book_idx] = guide_chapters
    if not guide_chapters:
        print(f"INFO: pas de contenu guide pour {bom_book['book_title']!r} ({guide_name!r}) - normal si absent du guide source.")
    elif set(guide_chapters.keys()) != set(range(1, len(bom_book['chapters']) + 1)):
        print(f"ATTENTION: {bom_book['book_title']!r} a {len(bom_book['chapters'])} chapitres cote Livre de Mormon "
              f"mais le guide a les chapitres {sorted(guide_chapters.keys())}.")

guide_verse_index = {}  # (book_idx, chapter_num, verse_num) -> anchor_id
for (name, chap_num, verse_num), anchor in guide_verse_index_by_name.items():
    book_idx = guide_name_to_bom_idx.get(name)
    if book_idx is not None:
        guide_verse_index[(book_idx, chap_num, verse_num)] = anchor

# guide2 : meme mapping de noms (guide_name_to_bom_idx) que le guide 3, les
# deux sources Valletta nomment leurs livres pareil ("1 Nephi", "Words of
# Mormon", ...) - verifie sur les 15 livres avant d'ecrire ce code.
guide2_chapters_by_bom_idx = {}
for book_idx, bom_book in enumerate(bom_book_data, 1):
    guide_name = BOOK_NAME_MAP.get(bom_book['book_title'])
    guide2_chapters = guide2_books_by_name.get(guide_name, {})
    guide2_chapters_by_bom_idx[book_idx] = guide2_chapters
    if not guide2_chapters:
        print(f"INFO: pas de contenu guide2 pour {bom_book['book_title']!r} ({guide_name!r}).")
    elif set(guide2_chapters.keys()) != set(range(1, len(bom_book['chapters']) + 1)):
        print(f"ATTENTION guide2: {bom_book['book_title']!r} a {len(bom_book['chapters'])} chapitres LoM "
              f"mais guide2 a les chapitres {sorted(guide2_chapters.keys())}.")

guide2_verse_index = {}  # (book_idx, chapter_num, verse_num) -> anchor_id
for (name, chap_num, verse_num), anchor in guide2_verse_index_by_name.items():
    book_idx = guide_name_to_bom_idx.get(name)
    if book_idx is not None:
        guide2_verse_index[(book_idx, chap_num, verse_num)] = anchor

# guide3 (Verse by Verse) : meme mapping de noms que guide/guide2, ses en-tetes
# utilisent deja directement le nom court anglais ("1 Nephi", "Words of
# Mormon"...), identique a BOOK_NAME_MAP.values().
guide3_chapters_by_bom_idx = {}
for book_idx, bom_book in enumerate(bom_book_data, 1):
    guide_name = BOOK_NAME_MAP.get(bom_book['book_title'])
    guide3_chapters = guide3_books_by_name.get(guide_name, {})
    guide3_chapters_by_bom_idx[book_idx] = guide3_chapters
    if not guide3_chapters:
        print(f"INFO: pas de contenu guide3 pour {bom_book['book_title']!r} ({guide_name!r}).")
    elif set(guide3_chapters.keys()) != set(range(1, len(bom_book['chapters']) + 1)):
        print(f"ATTENTION guide3: {bom_book['book_title']!r} a {len(bom_book['chapters'])} chapitres LoM "
              f"mais guide3 a les chapitres {sorted(guide3_chapters.keys())}.")

guide3_verse_index = {}  # (book_idx, chapter_num, verse_num) -> anchor_id
for (name, chap_num, verse_num), anchor in guide3_verse_index_by_name.items():
    book_idx = guide_name_to_bom_idx.get(name)
    if book_idx is not None:
        guide3_verse_index[(book_idx, chap_num, verse_num)] = anchor

# guide5 (Book of Mormon Student Manual) : meme mapping de noms que les
# autres guides - le parseur donne deja les noms courts anglais canoniques.
guide5_chapters_by_bom_idx = {}
for book_idx, bom_book in enumerate(bom_book_data, 1):
    guide_name = BOOK_NAME_MAP.get(bom_book['book_title'])
    guide5_chapters_by_bom_idx[book_idx] = guide5_books_by_name.get(guide_name, {})

guide5_verse_index = {}  # (book_idx, chapter_num, verse_num) -> anchor_id
for (name, chap_num, verse_num), anchor in guide5_verse_index_by_name.items():
    book_idx = guide_name_to_bom_idx.get(name)
    if book_idx is not None:
        guide5_verse_index[(book_idx, chap_num, verse_num)] = anchor

# guide6 (JWW Notes) : meme mapping de noms que les autres guides - le
# parseur donne deja les noms courts anglais canoniques (BOOK_NAME_MAP.values()).
guide6_chapters_by_bom_idx = {}
for book_idx, bom_book in enumerate(bom_book_data, 1):
    guide_name = BOOK_NAME_MAP.get(bom_book['book_title'])
    guide6_chapters_by_bom_idx[book_idx] = guide6_books_by_name.get(guide_name, {})

guide6_verse_index = {}  # (book_idx, chapter_num, verse_num) -> anchor_id
for (name, chap_num, verse_num), anchor in guide6_verse_index_by_name.items():
    book_idx = guide_name_to_bom_idx.get(name)
    if book_idx is not None:
        guide6_verse_index[(book_idx, chap_num, verse_num)] = anchor

# guide7 (Book of Mormon Evidence) : le parseur donne deja les noms courts
# anglais canoniques (BOOK_NAME_MAP.values()), meme mapping que les autres.
guide7_chapters_by_bom_idx = {}
for book_idx, bom_book in enumerate(bom_book_data, 1):
    guide_name = BOOK_NAME_MAP.get(bom_book['book_title'])
    guide7_chapters_by_bom_idx[book_idx] = guide7_books_by_name.get(guide_name, {})

guide7_verse_index = {}  # (book_idx, chapter_num, verse_num) -> anchor_id
for (name, chap_num, verse_num), anchor in guide7_verse_index_by_name.items():
    book_idx = guide_name_to_bom_idx.get(name)
    if book_idx is not None:
        guide7_verse_index[(book_idx, chap_num, verse_num)] = anchor

# guide8 (Book of Mormon Minute) : meme mapping de noms que les autres.
guide8_chapters_by_bom_idx = {}
for book_idx, bom_book in enumerate(bom_book_data, 1):
    guide_name = BOOK_NAME_MAP.get(bom_book['book_title'])
    guide8_chapters_by_bom_idx[book_idx] = guide8_books_by_name.get(guide_name, {})

guide8_verse_index = {}  # (book_idx, chapter_num, verse_num) -> anchor_id
for (name, chap_num, verse_num), anchor in guide8_verse_index_by_name.items():
    book_idx = guide_name_to_bom_idx.get(name)
    if book_idx is not None:
        guide8_verse_index[(book_idx, chap_num, verse_num)] = anchor

# Repart de zero a chaque generation : les numeros de chapitre du guide ont
# des trous (livres/chapitres absents de la source), donc une ancienne
# execution peut laisser des fichiers a un chemin qui n'est plus le bon.
for d in ('chapters-fr', 'chapters-tah', 'guide', 'guide2', 'guide3', 'guide5', 'guide6', 'guide7', 'guide8'):
    shutil.rmtree(d, ignore_errors=True)
os.makedirs('chapters-fr', exist_ok=True)
if SITE_TAHITIEN:
    os.makedirs('chapters-tah', exist_ok=True)
os.makedirs('guide/chapters', exist_ok=True)
os.makedirs('guide2/chapters', exist_ok=True)
os.makedirs('guide3/chapters', exist_ok=True)
os.makedirs('guide5/chapters', exist_ok=True)
os.makedirs('guide6/chapters', exist_ok=True)
os.makedirs('guide7/chapters', exist_ok=True)
os.makedirs('guide8/chapters', exist_ok=True)

# ---------------------------------------------------------------------------
# Cameos : section AUTONOME distincte des 8 guides verset-par-verset - fiches
# biographiques/thematiques (bookofmormonexplorer.org/cameos), pas de signet,
# pas de lien vers un verset precis. Accessible depuis l'accueil par un
# bouton dedie (icone ampoule), pas via l'accordeon volume>livre>chapitre.
# Source deja assemblee (cameos-source/cameos.json) : le site d'origine est
# une SPA React sans rendu serveur, mais tout le contenu (index + texte
# d'analyse) est integre statiquement dans son bundle JS - extrait par
# script plutot que par navigation page a page (voir memoire du projet).
# ---------------------------------------------------------------------------

CAMEO_CATEGORIES = (
    ('major_speakers', 'major-speakers', 'Major Speakers', "Ceux qui ont écrit l'essentiel du Livre de Mormon."),
    ('minor_speakers', 'minor-speakers', 'Minor Speakers', "Des voix plus brèves, mais marquantes."),
    ('concepts', 'concepts', 'Concepts', "Des thèmes et expressions récurrents à travers le texte."),
    ('influences', 'influences', 'Influences', "Des liens textuels entre les auteurs du Livre de Mormon."),
)


def cameo_clean_field(value):
    """Certains champs de la source (ex. le nom d'une entree) contiennent du
    HTML brut (un lien vers churchofjesuschrist.org) - reduit au texte seul
    pour rester simple (demande explicite), puis echappe pour reinsertion
    sans danger dans notre propre HTML."""
    if not value:
        return ''
    if '<' in value:
        value = BeautifulSoup(value, 'html.parser').get_text(' ', strip=True)
    return html.escape(value)


def cameo_render_paragraphs(text):
    """La description (contrairement au texte d'analyse, deja extrait en
    texte pur) peut contenir des liens HTML bruts vers churchofjesuschrist.org
    - reduits au texte seul comme les autres champs (demande explicite de
    contenu simplifie), sinon les balises s'affichaient echappees en clair."""
    if not text:
        return ''
    parts = [p.strip() for p in text.split('\n\n') if p.strip()]
    cleaned = []
    for p in parts:
        if '<' in p:
            p = BeautifulSoup(p, 'html.parser').get_text(' ', strip=True)
            # get_text(' ', ...) insere un espace la ou une balise de lien
            # retiree se trouvait, laissant "( X )" au lieu de "(X)".
            p = re.sub(r'\(\s+', '(', p)
            p = re.sub(r'\s+\)', ')', p)
            p = re.sub(r' +([,.;:!?])', r'\1', p)
        cleaned.append(p)
    return ''.join(f'<p>{html.escape(p)}</p>' for p in cleaned)


def cameo_render_entry(entry):
    """Une entree top-level (personne/concept) peut avoir plusieurs
    sous-articles (entry['data']) - chacun devient une section, avec un
    sous-titre uniquement si son nom differe du titre principal (evite de
    repeter "Nephi, Son of Lehi" en sous-titre de sa propre bio)."""
    out = []
    for sub in entry['data']:
        name = cameo_clean_field(sub.get('name', ''))
        if name and name != cameo_clean_field(entry['name']):
            out.append(f'<h2 class="cameo-subheading">{name}</h2>')
        if sub.get('year'):
            out.append(f'<p class="cameo-meta">{html.escape(sub["year"])}</p>')
        if sub.get('description'):
            out.append(f'<div class="cameo-description">{cameo_render_paragraphs(sub["description"])}</div>')
        fact_1 = cameo_clean_field(sub.get('fact_1', ''))
        if fact_1:
            out.append(f'<p class="cameo-fact">💡 {fact_1}</p>')
        if sub.get('analysis_1'):
            out.append(f'<div class="cameo-analysis">{cameo_render_paragraphs(sub["analysis_1"])}</div>')
        # "fact_2" est parfois juste le libelle du bouton source ("Read
        # more...") plutot qu'un vrai fait - n'affiche le bandeau que si ce
        # n'est pas ce cas precis, mais garde toujours l'analyse qui suit.
        fact_2 = cameo_clean_field(sub.get('fact_2', ''))
        if fact_2 and fact_2 != 'Read more...':
            out.append(f'<p class="cameo-fact">💡 {fact_2}</p>')
        if sub.get('analysis_2'):
            out.append(f'<div class="cameo-analysis">{cameo_render_paragraphs(sub["analysis_2"])}</div>')
    return ''.join(out)


def write_cameos(source_path):
    with open(source_path, 'r', encoding='utf-8') as file:
        data = json.load(file)

    shutil.rmtree('cameos', ignore_errors=True)
    os.makedirs('cameos', exist_ok=True)

    category_tiles = ''
    for key, folder, label, blurb in CAMEO_CATEGORIES:
        os.makedirs(f'cameos/{folder}', exist_ok=True)
        entries = data[key]

        grid_tiles = ''
        for entry in entries:
            name = cameo_clean_field(entry['name'])
            grid_tiles += f'<a class="cameo-tile" href="{folder}/{entry["link"]}.html">{name}</a>'

        cat_html = PAGE_HEAD.format(title=label, styles_href='../styles.css', script_href='../script.js', lang='fr', extra_controls=TEXT_SIZE_CONTROL)
        cat_html += f'    <p class="cameo-back"><a href="../cameos.html">← Book of Mormon Voices</a></p>\n'
        cat_html += f'    <h1>{label}</h1>\n'
        cat_html += f'    <p class="cameo-intro">{blurb}</p>\n'
        cat_html += f'    <div class="cameo-grid">{grid_tiles}</div>\n'
        cat_html += PAGE_TAIL
        write(f'cameos/{folder}.html', cat_html)

        for entry in entries:
            detail_html = PAGE_HEAD.format(title=cameo_clean_field(entry['name']), styles_href='../../styles.css', script_href='../../script.js', lang='en', extra_controls=TEXT_SIZE_CONTROL)
            detail_html += f'    <p class="cameo-back"><a href="../{folder}.html">← {label}</a></p>\n'
            detail_html += f'    <h1>{cameo_clean_field(entry["name"])}</h1>\n'
            detail_html += f'<div class="cameo-content">{cameo_render_entry(entry)}</div>'
            detail_html += PAGE_TAIL
            write(f'cameos/{folder}/{entry["link"]}.html', detail_html)

        category_tiles += (
            f'<a class="cameo-category-tile" href="cameos/{folder}.html">'
            f'<h3>{label}</h3><p>{blurb}</p></a>'
        )

    landing_html = PAGE_HEAD.format(title='Book of Mormon Voices', styles_href='styles.css', script_href='script.js', lang='fr', extra_controls=TEXT_SIZE_CONTROL)
    landing_html += '    <p class="cameo-back"><a href="index.html">← Bibliothèque</a></p>\n'
    landing_html += '    <h1>Book of Mormon Voices</h1>\n'
    landing_html += '    <p class="cameo-intro">Analyses stylométriques des personnages et des thèmes du Livre de Mormon.</p>\n'
    landing_html += f'    <div class="cameo-category-grid">{category_tiles}</div>\n'
    landing_html += PAGE_TAIL
    write('cameos.html', landing_html)

    total_entries = sum(len(data[key]) for key, _, _, _ in CAMEO_CATEGORIES)
    print(f'Cameos : {total_entries} fiches sur {len(CAMEO_CATEGORIES)} categories.')


if SITE_CAMEOS:
    write_cameos('cameos-source/cameos.json')
else:
    # Le worktree checkout peut deja contenir cameos/+cameos.html commites -
    # les retirer explicitement plutot que de compter sur un filtrage en aval.
    shutil.rmtree('cameos', ignore_errors=True)
    if os.path.exists('cameos.html'):
        os.remove('cameos.html')


# ---------------------------------------------------------------------------
# "Conference generale analogie" - bibliotheque d'analogies profanes/personnelles
# extraites des discours de Conference generale. Source : fichiers .txt
# deposes dans conference-analogies-source/, produits par un projet Claude
# web separe (prompt+epub -> texte structure), jamais generes ici. Section
# autonome comme les cameos - pas de signet, un discours n'est jamais
# rattache a un verset precis du Livre de Mormon.
#
# Format source attendu par bloc (separes par une ligne de tirets/tirets
# cadratins) :
#   Conference generale du <date> [(session)]
#   <Orateur> - <Titre du discours>
#   Theme : ...
#   L'analogie : ...
#   Signification : ...
#   Lien : <url>
# Verifie empiriquement sur un fichier reel de 7 numeros (1971-1977, 427
# entrees) : la ligne Orateur-Titre est parfois absente ou dans le desordre
# pour des entrees consecutives du meme discours (le dernier orateur/titre
# vu est alors reporte), et des '**' markdown parasites peuvent entourer les
# lignes - normalises avant tout parsing plutot que de supposer un format
# strict. Les champs sont reperes par leur libelle, jamais par leur position
# de ligne - tout texte hors de ce motif (preambule, "ARRET"/"ARRET
# PARTIEL" de reprise, cloture) est ignore automatiquement.
# ---------------------------------------------------------------------------


# Deux formats de source coexistent (le 2e apparu avec le fichier
# 1981+ : plusieurs entrees Theme/L'analogie/Signification/Lien de suite
# sans separateur --- entre elles, juste une ligne vide devant chaque
# nouvelle ligne de date). CONF_ANALOGY_SPLIT_RE ne change PAS le
# comportement --- existant (deja verifie 427/427 sur 1971-1977.txt,
# y compris son format Orateur-Titre AVANT la date, ou une ligne vide
# devant "Conference generale du" apparait aussi mais AU MILIEU d'une
# seule entree - un split aveugle dessus y casserait le rattachement
# orateur/date). Un bloc --- est donc re-decoupe en sous-entrees UNIQUEMENT
# s'il contient plus d'un "Lien :" (signe fiable du format compact) ; les
# regex de champ s'arretent au prochain libelle connu (pas seulement a la
# prochaine ligne vide) pour ne jamais deborder sur le champ suivant quel
# que soit le format.
CONF_ANALOGY_SPLIT_RE = re.compile(r'\n\s*[─\-]{3,}\s*\n')
CONF_ANALOGY_SPLIT_COMPACT_RE = re.compile(r'\n\s*\n(?=Conf[ée]rence g[ée]n[ée]rale du )')
CONF_ANALOGY_DATE_RE = re.compile(r'Conf[ée]rence g[ée]n[ée]rale du ([^\n]+)')
CONF_ANALOGY_FIELD_BOUNDARY = r"(?=\n\s*\n|\n\s*(?:Th[eè]me|L'analogie|Signification|Lien)\s*:|\Z)"
CONF_ANALOGY_THEME_RE = re.compile(r'Th[eè]me\s*:\s*(.+?)\s*' + CONF_ANALOGY_FIELD_BOUNDARY, re.DOTALL)
CONF_ANALOGY_TEXT_RE = re.compile(r"L'analogie\s*:\s*(.+?)\s*" + CONF_ANALOGY_FIELD_BOUNDARY, re.DOTALL)
CONF_ANALOGY_SIGNIF_RE = re.compile(r'Signification\s*:\s*(.+?)\s*' + CONF_ANALOGY_FIELD_BOUNDARY, re.DOTALL)
CONF_ANALOGY_LIEN_RE = re.compile(r'Lien\s*:\s*(\S+)')
CONF_ANALOGY_DASH_LINE_RE = re.compile(r'^(.+?)\s+[–—‐―-]\s+(.+?)\s*$')
CONF_ANALOGY_KNOWN_PREFIXES = ('Conf', 'Thème', 'Theme', "L'analogie", 'Signification', 'Lien',
                                   # Phrases de conclusion/preambule de l'IA d'extraction qui contiennent un
                                   # tiret long et ressemblent donc a une ligne 'Orateur - Titre'
                                   "Fin de l'analyse", "L'analyse", 'ARR', 'Voici', 'Remarque')

CONF_ANALOGY_MONTH_FR = {
    'janvier': '01', 'fevrier': '02', 'février': '02', 'mars': '03', 'avril': '04',
    'mai': '05', 'juin': '06', 'juillet': '07', 'aout': '08', 'août': '08',
    'septembre': '09', 'octobre': '10', 'novembre': '11', 'decembre': '12', 'décembre': '12',
}


def slugify(text):
    # NFKD ne decompose pas les ligatures (Œ/œ, Æ/æ) - remplacees a la main
    # avant la decomposition des accents, sinon elles disparaissent
    # silencieusement au lieu de se rabattre sur leurs lettres latines.
    text = text.replace('Œ', 'OE').replace('œ', 'oe').replace('Æ', 'AE').replace('æ', 'ae')
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    text = re.sub(r'[^a-zA-Z0-9]+', '-', text).strip('-').lower()
    return text or 'x'


def parse_conference_issue_date(date_raw):
    """'3 avril 1971' ou '6 octobre 1972 (Reunion de la Pretrise)' ->
    (issue_key '1971-04', issue_label 'Avril 1971', session_label ou None)."""
    # Plage "30 septembre et 1er octobre 1989" : seul le dernier mois (celui de
    # l'edition officielle) compte. Les jours ordinaux "1er"/"1ᵉʳ" sont acceptes.
    m = re.match(r'\s*(?:(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)\s+)?\d+\S*\s+(?:[^\d\s]+\s+et\s+\d+\S*\s+)?([^\d\s]+)\s+(\d{4})\s*(?:\(([^)]+)\))?', date_raw)
    if not m:
        return None, None, None
    month_word, year, session = m.groups()
    month_key = month_word.lower()
    # La Conference generale n'a jamais officiellement lieu en mars/septembre :
    # une session (reunion de la Pretrise, allocution aux femmes...) peut
    # se tenir jusqu'a ~2 semaines avant le week-end principal, mais reste
    # rattachee a l'edition d'avril/octobre de la meme annee, jamais a une
    # edition "mars"/"septembre" distincte - sans ce rattachement, ces
    # sessions se retrouvent scindees en un faux numero separe (trouve sur
    # le fichier 1978-1989 : 10 numeros casses en 2 avant ce fix).
    month_key = {'septembre': 'octobre', 'mars': 'avril', 'fevrier': 'avril', 'février': 'avril'}.get(month_key, month_key)
    month_num = CONF_ANALOGY_MONTH_FR.get(month_key)
    if not month_num:
        return None, None, None
    issue_key = f'{year}-{month_num}'
    issue_label = f'{month_key.capitalize()} {year}'
    return issue_key, issue_label, session.strip() if session else None


def parse_conference_analogies_sources(folder):
    if not os.path.isdir(folder):
        return []
    entries = []
    seen_entries = set()
    for fname in sorted(os.listdir(folder)):
        if not fname.lower().endswith('.txt'):
            continue
        with open(os.path.join(folder, fname), 'r', encoding='utf-8') as file:
            text = file.read()
        text = text.replace('\r\n', '\n')
        text = re.sub(r'\*\*', '', text)  # marqueurs markdown gras parasites

        last_issue_key = last_issue_label = last_session = None
        last_speaker = last_title = None
        raw_blocks = CONF_ANALOGY_SPLIT_RE.split(text)
        blocks = []
        for raw_block in raw_blocks:
            if len(CONF_ANALOGY_LIEN_RE.findall(raw_block)) > 1:
                blocks.extend(CONF_ANALOGY_SPLIT_COMPACT_RE.split(raw_block))
            else:
                blocks.append(raw_block)
        for block in blocks:
            lien_m = CONF_ANALOGY_LIEN_RE.search(block)
            if not lien_m:
                continue  # pas un bloc d'analogie (preambule/ARRET/cloture)
            theme_m = CONF_ANALOGY_THEME_RE.search(block)
            analogie_m = CONF_ANALOGY_TEXT_RE.search(block)
            signif_m = CONF_ANALOGY_SIGNIF_RE.search(block)
            if not (theme_m and analogie_m and signif_m):
                continue
            if len(theme_m.group(1)) > 80:
                # Un theme n'est jamais une phrase longue (toujours 1-3 mots
                # dans toutes les sources vues) - un match anormalement long
                # signale un format non reconnu (le champ a debordé sur le
                # reste du bloc) : on ignore l'entree plutot que d'ecrire un
                # nom de fichier absurde (deja cause un crash une fois).
                continue

            date_m = CONF_ANALOGY_DATE_RE.search(block)
            if date_m:
                issue_key, issue_label, session = parse_conference_issue_date(date_m.group(1).strip())
                if issue_key:
                    last_issue_key, last_issue_label, last_session = issue_key, issue_label, session

            speaker = title = None
            # On garde la DERNIERE ligne Orateur-Titre valide avant le champ Theme : les notes
            # parasites de l'IA d'extraction (recap, en-tete de session) precedent toujours la vraie ligne.
            for line in block[:theme_m.start()].split('\n'):
                s = line.strip().lstrip('#> ').strip()  # titres markdown parasites (## Orateur - Titre)
                if not s or s.startswith(CONF_ANALOGY_KNOWN_PREFIXES):
                    continue
                stm = CONF_ANALOGY_DASH_LINE_RE.match(s)
                if stm:
                    cand_speaker, cand_title = stm.group(1).strip(), stm.group(2).strip()
                    # Ecarte les notes/en-tetes de l'IA d'extraction a tiret long
                    # ("1. Octobre 1991 - a completer", "REUNION GENERALE ... - 23
                    # septembre 2000") qui precedent parfois la vraie ligne Orateur-Titre.
                    if (cand_speaker[0].isdigit() or cand_speaker.isupper() or len(cand_speaker) > 60
                            or re.search(r'(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+\d{4}\s*$', cand_title, re.I)):
                        continue
                    speaker, title = cand_speaker, cand_title
            if speaker:
                last_speaker, last_title = speaker, title

            if not last_issue_key or not last_speaker:
                continue  # bloc orphelin sans contexte connu - ignore plutot que planter

            dedupe_key = (last_issue_key, last_speaker, last_title, theme_m.group(1).strip(), analogie_m.group(1).strip())
            if dedupe_key in seen_entries:
                continue  # meme analogie livree dans 2 fichiers (numero redonne en double) - jamais legitime
            seen_entries.add(dedupe_key)
            entries.append({
                'issue_key': last_issue_key, 'issue_label': last_issue_label, 'session_label': last_session,
                'speaker': last_speaker, 'title': last_title,
                'theme': theme_m.group(1).strip(),
                'analogie': analogie_m.group(1).strip(),
                'signification': signif_m.group(1).strip(),
                'lien': conf_analogy_lien_with_lang(lien_m.group(1).strip()),
            })
    return entries


def conf_analogy_lien_with_lang(url):
    # Sans lang= explicite, churchofjesuschrist.org redirige selon la
    # langue du navigateur (souvent lang=fra pour un visiteur francophone),
    # et beaucoup de discours anciens n'ont pas de traduction francaise a
    # cette URL -> 404. Les liens sources sont toujours l'URL anglaise
    # (celle utilisee pour l'extraction) donc on force lang=eng, qui
    # existe garanti pour chaque discours reference.
    if 'lang=' in url:
        return url
    sep = '&' if '?' in url else '?'
    return f'{url}{sep}lang=eng'


def group_conference_analogies_by_issue(entries):
    issues = {}
    for e in entries:
        issue = issues.setdefault(e['issue_key'], {'label': e['issue_label'], 'talks': {}})
        talk = issue['talks'].setdefault((e['speaker'], e['title']), {
            'speaker': e['speaker'], 'title': e['title'], 'analogies': []
        })
        talk['analogies'].append(e)
    return dict(sorted(issues.items()))


def group_conference_analogies_by_theme(entries):
    themes = {}
    for e in entries:
        themes.setdefault(e['theme'], []).append(e)
    return dict(sorted(themes.items(), key=lambda kv: kv[0].lower()))


def conference_analogy_card_html(entry, show_source):
    source_html = ''
    if show_source:
        session_suffix = f" ({entry['session_label']})" if entry.get('session_label') else ''
        source_html = (
            f'<p class="analogy-meta">{html.escape(entry["issue_label"])}{html.escape(session_suffix)}'
            f' — {html.escape(entry["speaker"])} · {html.escape(entry["title"])}</p>'
        )
    return f'''
        <div class="analogy-card">
            <span class="analogy-theme-tag">{html.escape(entry['theme'])}</span>
            {source_html}
            <p class="analogy-text"><strong>L'analogie :</strong> {html.escape(entry['analogie'])}</p>
            <p class="analogy-signif"><strong>Signification :</strong> {html.escape(entry['signification'])}</p>
            <a class="analogy-link" href="{html.escape(entry['lien'])}" target="_blank" rel="noopener noreferrer">Voir le discours ↗</a>
        </div>
'''


def write_conference_analogy_talk_page(issue_key, issue_label, talk_idx, talk, total_talks):
    cards = ''.join(conference_analogy_card_html(e, show_source=False) for e in talk['analogies'])
    page = PAGE_HEAD.format(
        title=f"{talk['speaker']} – {talk['title']}", styles_href='../../styles.css',
        script_href='../../script.js', lang='fr', extra_controls=TEXT_SIZE_CONTROL
    )
    page += '    <p class="analogy-back"><a href="../../conference-analogies.html">← Conference generale analogie</a></p>\n'
    page += f'    <p class="analogy-meta">{html.escape(issue_label)}</p>\n'
    page += f'    <h1>{html.escape(talk["speaker"])}</h1>\n'
    page += f'    <h2 class="analogy-talk-title">{html.escape(talk["title"])}</h2>\n'
    page += (
        f'    <div class="analogy-list" data-volume-key="conference-analogies" '
        f'data-volume-title="Conference generale analogie">{cards}</div>\n'
    )
    prev_link = f'<a href="talk_{talk_idx - 1}.html">Discours precedent</a>' if talk_idx > 1 else ''
    next_link = f'<a href="talk_{talk_idx + 1}.html">Discours suivant</a>' if talk_idx < total_talks else ''
    page += CHAPTER_NAV.format(prev_link=prev_link, next_link=next_link, index_href='../../conference-analogies.html')
    page += PAGE_TAIL
    write(f'conference-analogies/{issue_key}/talk_{talk_idx}.html', page)


def write_conference_analogy_theme_page(theme, entries_for_theme):
    slug = slugify(theme)
    page = PAGE_HEAD.format(
        title=theme, styles_href='../../styles.css', script_href='../../script.js',
        lang='fr', extra_controls=TEXT_SIZE_CONTROL
    )
    page += '    <p class="analogy-back"><a href="../../conference-analogies.html">← Conference generale analogie</a></p>\n'
    page += f'    <h1>{html.escape(theme)}</h1>\n'
    cards = ''.join(conference_analogy_card_html(e, show_source=True) for e in entries_for_theme)
    page += f'    <div class="analogy-list">{cards}</div>\n'
    page += PAGE_TAIL
    write(f'conference-analogies/theme/{slug}.html', page)
    return slug


conf_analogy_entries = parse_conference_analogies_sources('conference-analogies-source') if SITE_CONFERENCE_ANALOGIES else []
conf_analogy_issues = group_conference_analogies_by_issue(conf_analogy_entries)
conf_analogy_themes = group_conference_analogies_by_theme(conf_analogy_entries)

if conf_analogy_issues:
    # Purge avant regeneration - un renommage de slug (theme/orateur) ou un
    # numero retire de la source laisserait sinon une page orpheline, comme
    # deja gere pour cameos/ ci-dessus.
    shutil.rmtree('conference-analogies', ignore_errors=True)
    analogy_book_data = []
    analogy_issue_keys = []
    analogy_search_index = []
    for issue_key, issue in conf_analogy_issues.items():
        analogy_issue_keys.append(issue_key)
        chapters = []
        talks = list(issue['talks'].values())
        for talk_idx, talk in enumerate(talks, 1):
            write_conference_analogy_talk_page(issue_key, issue['label'], talk_idx, talk, len(talks))
            for e in talk['analogies']:
                analogy_search_index.append({
                    'i': issue['label'], 'k': issue_key, 's': talk['speaker'], 't': talk['title'],
                    'h': e['theme'], 'a': e['analogie'], 'g': e['signification'], 'l': e['lien'],
                    'u': f'conference-analogies/{issue_key}/talk_{talk_idx}.html',
                })
            chapters.append({'title': f"{talk['speaker']} – {talk['title']}"})
        analogy_book_data.append({'book_title': issue['label'], 'chapters': chapters})

    def analogy_chapter_href(book_idx, chap_idx, chapter):
        return f'conference-analogies/{analogy_issue_keys[book_idx - 1]}/talk_{chap_idx}.html'

    analogy_theme_tiles = ''
    for theme, entries_for_theme in conf_analogy_themes.items():
        slug = write_conference_analogy_theme_page(theme, entries_for_theme)
        analogy_theme_tiles += (
            f'<a class="analogy-theme-tile" href="conference-analogies/theme/{slug}.html">'
            f'<h3>{html.escape(theme)}</h3><p>{len(entries_for_theme)} analogie(s)</p></a>'
        )

    analogy_landing = PAGE_HEAD.format(
        title='Conference generale analogie', styles_href='styles.css', script_href='script.js', lang='fr', extra_controls=''
    )
    analogy_landing += '    <p class="analogy-back"><a href="index.html">← Bibliothèque</a></p>\n'
    analogy_landing += '    <h1>Conference generale analogie</h1>\n'
    analogy_landing += (
        '    <p class="analogy-intro">Analogies profanes et personnelles utilisées par les orateurs '
        'de la Conférence générale.</p>\n'
    )
    analogy_landing += (
        '    <div class="analogy-search" id="analogy-search" role="search" data-index="conference-analogies-search.json">\n'
        '      <div class="analogy-search-field">\n'
        '        <svg class="analogy-search-icon" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">'
        '<circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" stroke-width="2"/>'
        '<path d="M20 20l-4-4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>\n'
        '        <input type="search" id="analogy-search-input" class="analogy-search-input" '
        'placeholder="Rechercher une analogie, un orateur, un thème…" aria-label="Rechercher dans la Conférence générale" '
        'autocomplete="off" spellcheck="false" enterkeyhint="search">\n'
        '        <button type="button" id="analogy-search-clear" class="analogy-search-clear" '
        'aria-label="Effacer la recherche" hidden>×</button>\n'
        '      </div>\n'
        '      <div class="analogy-search-filters" id="analogy-search-filters" hidden>\n'
        '        <label>Dans <select id="analogy-search-scope" aria-label="Portée de la recherche">'
        '<option value="all">Tout</option><option value="analogie">Analogie</option>'
        '<option value="signif">Signification</option><option value="speaker">Orateur / discours</option>'
        '<option value="theme">Thème</option></select></label>\n'
        '        <label>Trier <select id="analogy-search-sort" aria-label="Tri des résultats">'
        '<option value="rel">Pertinence</option><option value="new">Plus récent</option>'
        '<option value="old">Plus ancien</option></select></label>\n'
        '      </div>\n'
        '      <p class="analogy-search-status" id="analogy-search-status" role="status" aria-live="polite"></p>\n'
        '      <div class="analogy-search-results" id="analogy-search-results"></div>\n'
        '      <button type="button" id="analogy-search-more" class="analogy-search-more" hidden>Afficher plus de résultats</button>\n'
        '    </div>\n'
    )
    analogy_landing += '    <div id="analogy-browse">\n'
    analogy_landing += render_volume_block('Par numéro de Conférence', analogy_book_data, analogy_chapter_href)
    analogy_landing += '    <div id="continue-analogy-slot"></div>\n'
    analogy_landing += '    <h2 class="analogy-section-title">Par thème</h2>\n'
    analogy_landing += f'    <div class="analogy-theme-grid">{analogy_theme_tiles}</div>\n'
    analogy_landing += '    </div>\n'
    analogy_landing += PAGE_TAIL
    write('conference-analogies.html', analogy_landing)
    with open('conference-analogies-search.json', 'w', encoding='utf-8') as f:
        json.dump(analogy_search_index, f, ensure_ascii=False, separators=(',', ':'))
else:
    shutil.rmtree('conference-analogies', ignore_errors=True)
    if os.path.exists('conference-analogies.html'):
        os.remove('conference-analogies.html')
    if os.path.exists('conference-analogies-search.json'):
        os.remove('conference-analogies-search.json')

# --- index.html : bibliotheque -----------------------------------------
#
# N'affiche que le Livre de Mormon francais et tahitien - les 3 guides
# d'etude restent generes et pleinement fonctionnels (accessibles via les
# signets francais et par lien direct), seule leur entree dans cette liste
# a ete retiree sur demande explicite. Le bilingue/l'anglais/la Conference
# ont ete supprimes completement (plus de generation du tout, voir plus bas).

toc_reset_controls = AUTO_SCROLL_MENU_ROW
toc_reset_controls += reset_time_row('french', 'Réinitialiser (FR)' if SITE_TAHITIEN else 'Réinitialiser')
if SITE_TAHITIEN:
    toc_reset_controls += reset_time_row('tahitian', 'Réinitialiser (TAH)')
toc_html = PAGE_HEAD.format(title='Bibliotheque - Table des matieres', styles_href='styles.css', script_href='script.js', lang='fr', extra_controls=toc_reset_controls)
toc_html += '        <h1>Bibliotheque</h1>\n'
toc_html += '        <div id="continue-reading-slot"></div>\n'

toc_html += render_volume_block(
    'Livre de Mormon (francais)' if SITE_TAHITIEN else 'Livre de Mormon',
    bom_book_data,
    lambda bi, ci, ch: f'chapters-fr/chapter_{bi}_{ci}.html',
    cover={'src': 'covers/livre-de-mormon-fr.jpg'}
)

if SITE_TAHITIEN:
    toc_html += render_volume_block(
        'Te Buka a Moromona',
        bom_book_data,
        lambda bi, ci, ch: f'chapters-tah/chapter_{bi}_{ci}.html',
        book_title_fn=book_display_title_tah,
        chapter_title_fn=chapter_display_title_tah,
        cover={'src': 'covers/te-buka-a-moromona-tah.jpg', 'class': 'volume-cover-green'}
    )

if SITE_CAMEOS:
    toc_html += '''
        <a class="cameo-home-button" href="cameos.html">
            <span class="cameo-home-icon" aria-hidden="true">💡</span>
            <span>Book of Mormon Voices</span>
        </a>
'''

# Bibliotheque des chiasmes (chiasmes.html, ajoutee le 2026-12-05)
toc_html += '''
        <a class="analogy-home-button" href="chiasmes.html">
            <span class="analogy-home-icon" aria-hidden="true">🔎</span>
            <span>Chiasmes du Livre de Mormon</span>
        </a>
'''

if conf_analogy_issues:
    toc_html += '''
        <a class="analogy-home-button" href="conference-analogies.html">
            <span class="analogy-home-icon" aria-hidden="true">📜</span>
            <span>Conference generale analogie</span>
        </a>
'''

toc_html += PAGE_TAIL
write('index.html', toc_html)

# Position globale (1..total) de chaque chapitre toutes livres confondus -
# identique en francais/tahitien (meme structure de livres/chapitres) - sert
# uniquement a calculer le pourcentage de progression affiche sur le bouton
# "Continuer la lecture" de l'accueil (badge cote client, cf. script.js).
BOM_CHAPTER_GLOBAL_INDEX = {}
_bom_running_chapter = 0
for _book_idx_g, _book_g in enumerate(bom_book_data, 1):
    for _chap_idx_g in range(1, len(_book_g['chapters']) + 1):
        _bom_running_chapter += 1
        BOM_CHAPTER_GLOBAL_INDEX[(_book_idx_g, _chap_idx_g)] = _bom_running_chapter
BOM_TOTAL_CHAPTERS = _bom_running_chapter

def bom_next_chapter_file(book_idx, chap_idx):
    # Chapitre suivant en traversant les limites de livre (contrairement a
    # next_link, qui reste volontairement vide en fin de livre pour la
    # navigation manuelle) - sert UNIQUEMENT au defilement automatique
    # infini cote JS (data-next-chapter-href, cf. setupAutoScrollReading
    # dans script.js), qui doit pouvoir enchainer ex. 1 Nephi 22 -> 2 Nephi 1
    # sans jamais revenir a la Bibliotheque. None en toute fin de Moroni.
    book = bom_book_data[book_idx - 1]
    if chap_idx < len(book['chapters']):
        return f'chapter_{book_idx}_{chap_idx + 1}.html'
    if book_idx < len(bom_book_data):
        return f'chapter_{book_idx + 1}_1.html'
    return None

# --- Noms et titres du Christ soulignes en bleu (Livre de Mormon francais) ---
# Titres clairs : soulignes partout. Expressions de plusieurs mots : casse
# ignoree ; mot seul : majuscule obligatoire. Inclut les formulations
# reellement presentes dans le texte (ex. "Chef eternel", "Dieu vrai et vivant").
CHRIST_TITLES = """Tout-Puissant|Dieu Tout-Puissant|Alpha et Oméga|Christ|Christ Jésus|Christ le Fils
Créateur|Père Éternel|Dieu Éternel|Tête Éternelle|Chef éternel|Juge Éternel|Père du ciel
Père du ciel et de la terre|Fondateur de la Paix|Dieu|Dieu d'Abraham|Dieu d'Abraham, d'Isaac et de Jacob
Dieu d'Abraham, et d'Isaac, et de Jacob|Dieu d'Abraham, d'Isaac et le Dieu de Jacob
Dieu d'Abraham, et le Dieu d'Isaac, et le Dieu de Jacob|Dieu d'Isaac|Dieu d'Israël|Dieu de Jacob
Dieu des miracles|Dieu de la nature|Dieu de toute la terre|Bon berger|Grand Créateur|Grand Esprit
Saint Enfant|Saint Dieu|Saint Messie|Saint d'Israël|Saint de Jacob|Emmanuel|Jéhovah|Jésus|Jésus-Christ
Gardien de la porte|Roi du ciel|Agneau|Agneau de Dieu|Seigneur|Seigneur Dieu|Seigneur Dieu Tout-Puissant
Seigneur Dieu Omnipotent|Seigneur Dieu des Armées|Seigneur Jéhovah|Seigneur Jésus|Seigneur Jésus-Christ
Seigneur des Armées|Seigneur de la Vigne|Seigneur Omnipotent|Médiateur|Messie|Dieu Puissant
Puissant d'Israël|Puissant de Jacob|Très-Haut|Dieu Très-Haut|Fils Unique du Père|Fils Unique
Prince de la Paix|Rédempteur|Rédempteur d'Israël|Rédempteur, le Saint d'Israël|Rédempteur du monde
Sauveur|Sauveur Jésus-Christ|Sauveur du monde|Fils de Dieu|Fils de la Justice|Fils du Père Éternel
Fils du Dieu Éternel|Fils du Dieu Vivant|Fils du Dieu Très-Haut|Être Suprême|Créateur Suprême
Vrai et Vivant Dieu|Dieu vrai et vivant|Vrai Messie|Vrai Berger|grand et véritable berger|Vrai Cep|Alpha et l'Oméga|Christ, le Fils|Dieu de miracles|Dieu saint|Sauveur, Jésus-Christ""".replace(chr(10), '|').split('|')

# Mots ambigus : soulignes UNIQUEMENT au verset indique.
CHRIST_AMBIGUOUS = {
    ('Mosiah', 4, 19): ['Être'],
    ('2 Néphi', 31, 15): ['Bien-aimé'],
    ('Hélaman', 5, 47): ['Bien-Aimé'],
    ('2 Néphi', 31, 11): ['Fils Bien-aimé'],
    ('2 Néphi', 19, 6): ['Conseiller', 'Père', 'Admirable'],
    ('Jacob', 7, 22): ['Père'],
    ('Jacob', 4, 17): ['Tête', 'la principale'],
    ('2 Néphi', 2, 10): ['Saint'],
    ('3 Néphi', 22, 5): ['Époux'],
    ('2 Néphi', 16, 5): ['Roi'],
    ('3 Néphi', 11, 8): ['Homme'],
    ('Jacob', 5, 4): ['Maître'],
    ('1 Néphi', 22, 20): ['Prophète'],
    ('1 Néphi', 15, 15): ['Rocher'],
    ('1 Néphi', 13, 41): ['Berger'],
    ('2 Néphi', 31, 13): ['Fils'],
    ('Jacob', 4, 16): ['Pierre'],
}

def christ_title_pattern(title, ignore_case):
    pattern = re.escape(title).replace("'", "['’]").replace(r'\ ', r'\s+')
    return f'(?i:{pattern})' if ignore_case else pattern

def underline_christ_names(text, ref=None):
    # Une seule passe, expression la plus longue d'abord : pas de chevauchement.
    candidates = [(t, ' ' in t and t != 'Fils de Dieu') for t in CHRIST_TITLES]
    candidates += [(t, True) for t in CHRIST_AMBIGUOUS.get(ref, [])]
    candidates.sort(key=lambda c: len(c[0]), reverse=True)
    regex = r'(?<![\w-])(?:' + '|'.join(christ_title_pattern(*c) for c in candidates) + r')(?![\w-])'
    return re.sub(regex, lambda m: f'<span class="nom-christ">{m.group(0)}</span>', text)

# --- Chiasmes (LdM francais) : chiasmes.json, une entree par chiasme ---
# Chaque ligne A/B/.../B'/A' = mots EXACTS des versets, dans l'ordre ; les
# lignes mises bout a bout doivent redonner tout le texte des versets
# (verifie ci-dessous, sinon le chiasme est ignore avec un avertissement).
# Affichage : etiquette "Chiasme" au 1er verset (visible seulement si
# l'interrupteur "Chiasmes" du menu "..." est active) ; un clic remplace les
# versets par la structure en escalier, le(s) pivot(s) soulignes en bleu.
ICON_CHIASME = ('<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" '
                'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
                'stroke-linejoin="round"><path d="M4 4h16M7 9h10M10 14h4M7 19h10"></path></svg>')
CHIASME_TOGGLE_ROW = ('<button type="button" class="menu-row" data-chiasme-toggle '
                      'role="menuitemcheckbox" aria-checked="false">'
                      f'<span class="menu-row-icon chiasme-icon">{ICON_CHIASME}</span>'
                      '<span class="menu-row-label">Chiasmes</span>'
                      '<span class="menu-row-switch" aria-hidden="true"></span>'
                      '</button>')

try:
    with open('chiasmes.json', encoding='utf-8') as _cf:
        CHIASMES = json.load(_cf)
except FileNotFoundError:
    CHIASMES = []
# (book_idx, chap) -> {premier_verset: chiasme}
CHIASMES_BY_START = {}
for _c in CHIASMES:
    CHIASMES_BY_START.setdefault((_c['book_idx'], _c['chapter']), {}).setdefault(_c['verses'][0], []).append(_c)


def _chiasme_norm(s):
    return re.sub(r'\s+', ' ', s).strip()


def render_chiasme(ch, verse_texts, book_title, chap_idx):
    # verse_texts : {num: texte brut du verset}. Renvoie (etiquette, bloc)
    # ou None si les lignes ne correspondent pas exactement au texte.
    full = _chiasme_norm(' '.join(verse_texts[v] for v in ch['verses']))
    if _chiasme_norm(' '.join(t for _, t in ch['lines'])) != full:
        print(f"AVERTISSEMENT chiasme {ch['id']} ignore : lignes != texte des versets")
        return None
    # Verset de chaque ligne (pour les noms du Christ ambigus, par verset)
    bounds, pos = [], 0
    for v in ch['verses']:
        pos += len(_chiasme_norm(verse_texts[v])) + 1
        bounds.append((pos, v))
    letters = [l for l, _ in ch['lines']]
    n = len(letters)
    # Pivot : la ou les lignes du centre
    # = ligne(s) de la plus haute lettre simple (E, F...) la/les plus proche(s) du centre
    _bases = [l.rstrip("'") for l in letters]
    _top = max((b for b in _bases if len(b) == 1 and b.isupper()), default=None)
    _real = [i for i, l in enumerate(letters) if l != '-']  # '-' = texte hors chiasme (demi-verset)
    _mid = (_real[0] + _real[-1]) / 2 if _real else (n - 1) / 2
    _cands = [i for i, b in enumerate(_bases) if b == _top] or _real or list(range(n))
    _d = min(abs(i - _mid) for i in _cands)
    pivots = {i for i in _cands if abs(i - _mid) <= _d + 1}
    if ch.get('pivots'):  # pivot marque a la main dans la liste
        pivots = set(ch['pivots'])
    # Couleur par paire (A/A', B/B'...) et mots en echo (gras)
    _keys = [l.rstrip("'") for l in letters]
    _order = list(dict.fromkeys(_keys))
    def _stems(t):
        return {(w[:6] if len(w) > 6 else w) for w in (x.lower() for x in re.findall(r'\w+', t))
                if len(w) >= 3 and w not in FR_STOPWORDS and not w.isdigit()}
    _line_stems = [_stems(t) for _, t in ch['lines']]
    _echo = []
    for i, k in enumerate(_keys):
        other = set()
        for j, k2 in enumerate(_keys):
            if j != i and k2 == k and k != '-':
                other |= _line_stems[j]
        _echo.append(_line_stems[i] & other)
    def _bold(html_s, stems):
        if not stems:
            return html_s
        def _w(m):
            w = m.group(0); lw = w.lower(); st = lw[:6] if len(lw) > 6 else lw
            return f'<b class="chiasme-echo">{w}</b>' if (len(lw) >= 3 and st in stems and lw not in FR_STOPWORDS) else w
        parts = re.split(r'(<[^>]+>)', html_s)
        return ''.join(x if x.startswith('<') else re.sub(r'\w+', _w, x) for x in parts)
    # Debut de chaque verset (position dans le texte normalise)
    _vstart, _p = {}, 0
    for v in ch['verses']:
        _vstart[v] = _p
        _p += len(_chiasme_norm(verse_texts[v])) + 1
    rows, pos = '', 0
    for i, (letter, text) in enumerate(ch['lines']):
        verse = next(v for b, v in bounds if pos < b)
        text = _chiasme_norm(text)
        _ls, _le = pos, pos + len(text)
        pos += len(text) + 1
        # numeros de verset commencant dans cette ligne (marqueurs inseres de la fin vers le debut)
        for v in sorted((v for v, st in _vstart.items() if _ls <= st < _le), key=lambda v: -_vstart[v]):
            o = _vstart[v] - _ls
            text = text[:o] + f'\ue000{v}\ue001' + text[o:]
        base = letter.rstrip("'")
        if letter == '-':
            level = 0
        elif base[:1].isupper() or (base[:1].islower() and not any(l[:1].isupper() for l in letters)):
            level = ord(base[0].upper()) - ord('A') + (1 if base[1:2].islower() else 0)
        else:  # sous-lettres (w1, x2...) : un cran sous la plus haute majuscule
            level = max(ord(l[0]) - ord('A') for l in letters if l[:1].isupper()) + 1
        body = underline_christ_names(text, (book_display_title(book_title), chap_idx, verse))
        body = _bold(body, _echo[i])
        body = re.sub(r'\ue000(\d+)\ue001', r'<sup class="chiasme-vnum">\1</sup>', body)
        cls = 'chiasme-line chiasme-pivot' if i in pivots else 'chiasme-line'
        if letter == '-':
            rows += (f'<div class="chiasme-line chiasme-ctx" style="--lvl:0">'
                     f'<span class="chiasme-letter"></span><span class="chiasme-text">{body}</span></div>')
            continue
        _pc = _order.index(_keys[i]) % 8
        rows += (f'<div class="{cls} chiasme-c{_pc}" style="--lvl:{level}">'
                 f'<span class="chiasme-letter">{letter}</span>'
                 f'<span class="chiasme-text">{body}</span></div>')
    vrange = (f"{ch['verses'][0]}-{ch['verses'][-1]}" if len(ch['verses']) > 1
              else str(ch['verses'][0]))
    vlist = ' '.join(f'v{v}' for v in ch['verses'])
    tag = (f'<button type="button" class="chiasme-tag" data-chiasme-id="{ch["id"]}" '
           f'title="Afficher la structure du chiasme">Chiasme {ch["pattern"]}</button>')
    _maxlvl = max(int(re.search(r'--lvl:(\d+)', r).group(1)) for r in re.findall(r'--lvl:\d+', rows)) or 1
    _step = round(min(1.1, 6.0 / _maxlvl), 3)  # retrait total plafonne (~6em) pour les longs chiasmes
    block = (f'<div class="chiasme-struct" id="chiasme-{ch["id"]}" data-chiasme-verses="{vlist}" style="--step:{_step}em" hidden>'
             f'<button type="button" class="chiasme-tag chiasme-close" data-chiasme-id="{ch["id"]}" '
             f'title="Revenir aux versets">Chiasme {ch["pattern"]} — versets {vrange} ✕</button>'
             f'{rows}<div class="chiasme-source">{ch.get("source", "")}</div></div>')
    return tag, block


# --- Volume 2 : Livre de Mormon francais seul, avec signets vers le guide ---

for book_idx, book in enumerate(bom_book_data, 1):
    for chap_idx, chapter in enumerate(book['chapters'], 1):
        verses_html = ''
        # Chiasmes de ce chapitre : etiquette au 1er verset, bloc apres le dernier
        chiasme_tags, chiasme_blocks = {}, {}
        _chap_chiasmes = CHIASMES_BY_START.get((book_idx, chap_idx), {})
        if _chap_chiasmes:
            _raw = {}
            for _v in chapter['verses']:
                _n, _t = split_verse_number(_v['francais'])
                if _n is not None:
                    _raw[_n] = _t
            for _start, _chs in _chap_chiasmes.items():
                for _ch in _chs:  # plusieurs chiasmes peuvent commencer au meme verset
                    if all(v in _raw for v in _ch['verses']):
                        _r = render_chiasme(_ch, _raw, book['book_title'], chap_idx)
                        if _r:
                            chiasme_tags[_start] = chiasme_tags.get(_start, '') + _r[0]
                            chiasme_blocks.setdefault(_ch['verses'][-1], []).append(_r[1])
        for verse in chapter['verses']:
            verse_num, verse_text = split_verse_number(verse['francais'])
            if verse_num is None:
                verses_html += f'<p class="verse-fr">{underline_christ_names(verse_text)}</p>'
                continue
            verse_text = underline_christ_names(verse_text, (book_display_title(book['book_title']), chap_idx, verse_num))
            verses_html += f'<p class="verse-fr" id="v{verse_num}">'
            verses_html += chiasme_tags.get(verse_num, '')
            verses_html += f'<sup>{verse_num}</sup>{verse_text}'
            anchor = guide_verse_index.get((book_idx, chap_idx, verse_num))
            if anchor:
                guide_link = f'../guide/chapters/chapter_{book_idx}_{chap_idx}.html#{anchor}'
                verses_html += bookmark_link(guide_link, 'guide', "Voir le commentaire du guide d'etude (Gospel Doctrine)", f'{book_idx}_{chap_idx}_{verse_num}_guide')
            anchor2 = guide2_verse_index.get((book_idx, chap_idx, verse_num))
            if anchor2:
                guide2_link = f'../guide2/chapters/chapter_{book_idx}_{chap_idx}.html#{anchor2}'
                verses_html += bookmark_link(guide2_link, 'guide2', "Voir le commentaire du guide d'etude (Start to Finish)", f'{book_idx}_{chap_idx}_{verse_num}_guide2')
            anchor3 = guide3_verse_index.get((book_idx, chap_idx, verse_num))
            if anchor3:
                guide3_link = f'../guide3/chapters/chapter_{book_idx}_{chap_idx}.html#{anchor3}'
                verses_html += bookmark_link(guide3_link, 'guide3', "Voir le commentaire Verse by Verse", f'{book_idx}_{chap_idx}_{verse_num}_guide3')
            anchor5 = guide5_verse_index.get((book_idx, chap_idx, verse_num))
            if anchor5:
                guide5_link = f'../guide5/chapters/chapter_{book_idx}_{chap_idx}.html#{anchor5}'
                verses_html += bookmark_link(guide5_link, 'guide5', "Voir le commentaire du Manuel de l'eleve", f'{book_idx}_{chap_idx}_{verse_num}_guide5')
            anchor6 = guide6_verse_index.get((book_idx, chap_idx, verse_num))
            if anchor6:
                guide6_link = f'../guide6/chapters/chapter_{book_idx}_{chap_idx}.html#{anchor6}'
                verses_html += bookmark_link(guide6_link, 'guide6', "Voir le commentaire ScripturePlus", f'{book_idx}_{chap_idx}_{verse_num}_guide6')
            anchor7 = guide7_verse_index.get((book_idx, chap_idx, verse_num))
            if anchor7:
                guide7_link = f'../guide7/chapters/chapter_{book_idx}_{chap_idx}.html#{anchor7}'
                verses_html += bookmark_link(guide7_link, 'guide7', "Voir BOM Evidence", f'{book_idx}_{chap_idx}_{verse_num}_guide7')
            anchor8 = guide8_verse_index.get((book_idx, chap_idx, verse_num))
            if anchor8:
                guide8_link = f'../guide8/chapters/chapter_{book_idx}_{chap_idx}.html#{anchor8}'
                verses_html += bookmark_link(guide8_link, 'guide8', "Voir BOM Minute", f'{book_idx}_{chap_idx}_{verse_num}_guide8')
            verses_html += '</p>'
            verses_html += ''.join(chiasme_blocks.get(verse_num, []))

        introduction_html = ''
        if chapter['introduction']:
            introduction_html = f'<p class="verse-fr introduction">{underline_christ_names(chapter["introduction"]["francais"])}</p>'

        prev_link = f'<a href="chapter_{book_idx}_{chap_idx-1}.html">Chapitre precedent</a>' if chap_idx > 1 else ''
        next_link = f'<a href="chapter_{book_idx}_{chap_idx+1}.html">Chapitre suivant</a>' if chap_idx < len(book['chapters']) else ''
        next_chapter_file = bom_next_chapter_file(book_idx, chap_idx)
        next_chapter_attr = f' data-next-chapter-href="{next_chapter_file}"' if next_chapter_file else ''

        display_chapter_title = chapter_display_title(book['book_title'], chapter['title'])
        html = PAGE_HEAD.format(title=display_chapter_title, styles_href='../styles.css', script_href='../script.js', lang='fr', extra_controls=TEXT_SIZE_CONTROL + BOOKMARK_FILTER_CONTROL + CHIASME_TOGGLE_ROW)
        html += f'    <div class="chapter-book-name">{book_display_title(book["book_title"])}</div>\n'
        html += f'    <h2 class="chapter-title">Chapitre {chap_idx}</h2>\n'
        html += f'<div class="verses-fr" data-book-idx="{book_idx}" data-chapter-idx="{chap_idx}" data-global-chapter="{BOM_CHAPTER_GLOBAL_INDEX[(book_idx, chap_idx)]}" data-volume-key="french" data-volume-title="Livre de Mormon (français)"{next_chapter_attr}>'
        html += introduction_html + verses_html
        html += '</div>'
        html += CHAPTER_NAV.format(prev_link=prev_link, next_link=next_link, index_href='../index.html')
        html += PAGE_TAIL

        write(f'chapters-fr/chapter_{book_idx}_{chap_idx}.html', html)

# --- Volume 3 : Livre de Mormon tahitien seul --------------------------------

if SITE_TAHITIEN:
    for book_idx, book in enumerate(bom_book_data, 1):
        for chap_idx, chapter in enumerate(book['chapters'], 1):
            verses_html = ''
            translation_fr_verses = {}
            for verse in chapter['verses']:
                verse_num, verse_text = split_verse_number(verse['tahitien'])
                verse_text = wrap_tah_words(verse_text, verse.get('francais', ''))
                if verse_num is None:
                    verses_html += f'<p class="verse-fr">{verse_text}</p>'
                    continue
                verses_html += f'<p class="verse-fr" id="v{verse_num}"><sup class="verse-num-tap" data-verse-tap="{verse_num}">{verse_num}</sup>{verse_text}</p>'
                _, fr_verse_text = split_verse_number(verse.get('francais', ''))
                translation_fr_verses[str(verse_num)] = fr_verse_text

            introduction_html = ''
            if chapter['introduction']:
                intro_text = wrap_tah_words(chapter["introduction"]["tahitien"], chapter["introduction"].get("francais", ''))
                intro_text = wrap_tah_dates(intro_text)
                introduction_html = f'<p class="verse-fr introduction">{intro_text}</p>'

            prev_link = f'<a href="chapter_{book_idx}_{chap_idx-1}.html">Chapitre precedent</a>' if chap_idx > 1 else ''
            next_link = f'<a href="chapter_{book_idx}_{chap_idx+1}.html">Chapitre suivant</a>' if chap_idx < len(book['chapters']) else ''
            next_chapter_file = bom_next_chapter_file(book_idx, chap_idx)
            next_chapter_attr = f' data-next-chapter-href="{next_chapter_file}"' if next_chapter_file else ''

            display_chapter_title = chapter_display_title_tah(book['book_title'], chapter['title'])
            # Reference tahitienne affichee en en-tete du mode Traduction plein
            # ecran (overlay verset par verset) - meme forme que .chapter-book-name
            # + .chapter-title de cette page (jamais la forme francaise), pour
            # rester coherent avec la page d'origine.
            translation_ref = f'{book_display_title_tah(book["book_title"])}, Pene {chap_idx}'
            html = PAGE_HEAD.format(title=display_chapter_title, styles_href='../styles.css', script_href='../script.js', lang='ty', extra_controls=TEXT_SIZE_CONTROL)
            html += f'    <div class="chapter-book-name">{book_display_title_tah(book["book_title"])}</div>\n'
            html += f'    <h2 class="chapter-title">Pene {chap_idx}</h2>\n'
            html += f'<div class="verses-tah" data-global-chapter="{BOM_CHAPTER_GLOBAL_INDEX[(book_idx, chap_idx)]}" data-volume-key="tahitian" data-volume-title="Te Buka a Moromona" data-translation-ref="{html_lib.escape(translation_ref)}"{next_chapter_attr}>'
            html += introduction_html + verses_html
            # Traduction francaise de chaque verset, embarquee en JSON inerte
            # (pas de fetch, pas de fichier separe - cf. mode Traduction plein
            # ecran dans script.js) - deja disponible ici (verse['francais']),
            # aucune nouvelle source de donnees. < echappe pour ne jamais
            # risquer de fermer prematurement ce <script> si un texte contenait
            # litteralement "</script". Enfant de .verses-tah (pas simple
            # frere) + classe plutot qu'id : recuperable via closest()+
            # querySelector() sur CHAQUE chapitre, y compris ceux injectes par
            # le defilement infini (id dupliquerait, getElementById ne
            # renverrait toujours que le 1er chapitre charge).
            translation_json = json.dumps(translation_fr_verses, ensure_ascii=False).replace('<', '\\u003c')
            html += f'<script type="application/json" class="translation-fr-verses">{translation_json}</script>'
            html += '</div>'
            html += CHAPTER_NAV.format(prev_link=prev_link, next_link=next_link, index_href='../index.html')
            html += PAGE_TAIL

            write(f'chapters-tah/chapter_{book_idx}_{chap_idx}.html', html)

def write_guide_volume(chapters_by_bom_idx, folder, volume_key, volume_title, content_fn, lang='en'):
    """Genere les pages chapitre d'un volume de commentaire lie au Livre de
    Mormon chapitre par chapitre (guide/guide2/guide3, et tout futur volume du
    meme genre). Chapitre precedent/suivant navigue TOUJOURS sur le chapitre
    reel du Livre de Mormon (+1/-1) - y compris vers un chapitre sans
    commentaire dans CE volume (page generee quand meme, sans entree) -
    jamais vers "le prochain chapitre qui a du commentaire", qui restait
    coince a l'interieur du guide et ignorait le Livre de Mormon lui-meme.
    """
    for book_idx, bom_book in enumerate(bom_book_data, 1):
        chapters = chapters_by_bom_idx[book_idx]
        if not chapters:
            continue
        full_book_name = BOOK_NAME_MAP.get(bom_book['book_title'], bom_book['book_title'])
        total_chapters = len(bom_book['chapters'])
        for chap_idx in range(1, total_chapters + 1):
            chapter = chapters.get(chap_idx)
            if chapter is not None:
                for entry in chapter['section'].find_all('div', class_='guide-entry'):
                    vstart = entry.get('data-verse-start')
                    vend = entry.get('data-verse-end')
                    if vstart is None:
                        continue
                    vstart, vend = int(vstart), int(vend)
                    pieces = []
                    for v in range(vstart, vend + 1):
                        verse_text = french_verse_text.get((book_idx, chap_idx, v))
                        if verse_text:
                            pieces.append(f'{to_superscript(v)}{verse_text}')
                        else:
                            print(f"ATTENTION: verset francais introuvable pour {bom_book['book_title']} {chap_idx}:{v} "
                                  f"(entree {volume_key} {vstart}-{vend}) - Copier/Partager n'inclura pas ce verset.")
                    if pieces:
                        ref = f'{chap_idx}:{vstart}' if vstart == vend else f'{chap_idx}:{vstart}-{vend}'
                        entry['data-verse-ref'] = f'{full_book_name} {ref}'
                        entry['data-verse-text'] = '\n\n'.join(pieces)
                content_html = content_fn(chapter['section'])
                title = chapter['title']
            else:
                content_html = '<p class="guide-empty">Aucun commentaire pour ce chapitre dans ce guide.</p>'
                title = f'{full_book_name} {chap_idx}'

            has_prev = chap_idx > 1
            has_next = chap_idx < total_chapters
            prev_link = f'<a href="chapter_{book_idx}_{chap_idx-1}.html">Chapitre precedent</a>' if has_prev else ''
            next_link = f'<a href="chapter_{book_idx}_{chap_idx+1}.html">Chapitre suivant</a>' if has_next else ''

            html = PAGE_HEAD.format(title=title, styles_href='../../styles.css', script_href='../../script.js', lang=lang, extra_controls=TEXT_SIZE_CONTROL)
            html += f'    <h1 style="color: var(--{GUIDE_COLOR_VAR[volume_key]})">{GUIDE_BOOKMARK_LABELS[volume_key]}</h1>\n    <h2>{title}</h2>\n'
            html += f'<div class="guide-content" data-book-idx="{book_idx}" data-chapter-idx="{chap_idx}" data-volume-key="{volume_key}" data-volume-title="{volume_title}">{content_html}</div>'
            html += CHAPTER_NAV.format(prev_link=prev_link, next_link=next_link, index_href='../../index.html')
            html += PAGE_TAIL

            write(f'{folder}/chapters/chapter_{book_idx}_{chap_idx}.html', html)

# --- Volume 4 : Book of Mormon Study Guide ----------------------------------

for n, item in enumerate(guide_intro_items, 1):
    content_html = guide_section_content_html(item['section'])
    prev_link = f'<a href="intro_{n-1}.html">Page precedente</a>' if n > 1 else ''
    next_link = f'<a href="intro_{n+1}.html">Page suivante</a>' if n < len(guide_intro_items) else ''

    html = PAGE_HEAD.format(title=item['title'], styles_href='../../styles.css', script_href='../../script.js', lang='en', extra_controls=TEXT_SIZE_CONTROL)
    html += f'    <h1 style="color: var(--{GUIDE_COLOR_VAR["guide"]})">{GUIDE_BOOKMARK_LABELS["guide"]}</h1>\n    <h2>{item["title"]}</h2>\n'
    html += f'<div class="guide-content" data-volume-key="guide" data-volume-title="Book of Mormon Study Guide">{content_html}</div>'
    html += CHAPTER_NAV.format(prev_link=prev_link, next_link=next_link, index_href='../../index.html')
    html += PAGE_TAIL

    write(f'guide/chapters/intro_{n}.html', html)

write_guide_volume(guide_chapters_by_bom_idx, 'guide', 'guide', 'Book of Mormon Study Guide', guide_section_content_html)

# --- Volume 6 : Book of Mormon Study Guide (Start to Finish) ----------------

write_guide_volume(guide2_chapters_by_bom_idx, 'guide2', 'guide2', 'Book of Mormon Study Guide (Start to Finish)', guide2_section_content_html)

# --- Volume 7 : Verse by Verse Book of Mormon --------------------------------

write_guide_volume(guide3_chapters_by_bom_idx, 'guide3', 'guide3', 'Verse by Verse Book of Mormon', vv_section_content_html)
write_guide_volume(guide5_chapters_by_bom_idx, 'guide5', 'guide5', "Book of Mormon Student Manual", student_manual_section_content_html, lang='fr')
write_guide_volume(guide6_chapters_by_bom_idx, 'guide6', 'guide6', 'ScripturePlus', jww_section_content_html)
write_guide_volume(guide7_chapters_by_bom_idx, 'guide7', 'guide7', 'BOM Evidence', evidence_section_content_html)
write_guide_volume(guide8_chapters_by_bom_idx, 'guide8', 'guide8', 'BOM Minute', bomm_section_content_html)

guide_chapter_count = sum(len(c) for c in guide_chapters_by_bom_idx.values())
guide2_chapter_count = sum(len(c) for c in guide2_chapters_by_bom_idx.values())
guide3_chapter_count = sum(len(c) for c in guide3_chapters_by_bom_idx.values())
guide5_chapter_count = sum(len(c) for c in guide5_chapters_by_bom_idx.values())
guide6_chapter_count = sum(len(c) for c in guide6_chapters_by_bom_idx.values())
guide7_chapter_count = sum(len(c) for c in guide7_chapters_by_bom_idx.values())
guide8_chapter_count = sum(len(c) for c in guide8_chapters_by_bom_idx.values())
print(f'{sum(len(b["chapters"]) for b in bom_book_data)} chapitres LoM, '
      f'{guide_chapter_count} chapitres guide, '
      f'{len(guide_intro_items)} pages intro, '
      f'{len(guide_verse_index)} versets avec signet guide. '
      f'{guide2_chapter_count} chapitres guide2, '
      f'{len(guide2_verse_index)} versets avec signet guide2. '
      f'{guide3_chapter_count} chapitres guide3, '
      f'{len(guide3_verse_index)} versets avec signet guide3. '
      f'{guide5_chapter_count} chapitres guide5, '
      f'{len(guide5_verse_index)} versets avec signet guide5. '
      f'{guide6_chapter_count} chapitres guide6, '
      f'{len(guide6_verse_index)} versets avec signet guide6. '
      f'{guide7_chapter_count} chapitres guide7, '
      f'{len(guide7_verse_index)} versets avec signet guide7. '
      f'{guide8_chapter_count} chapitres guide8, '
      f'{len(guide8_verse_index)} versets avec signet guide8.')

# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------

css_content = '''
:root {
    color-scheme: light dark;
    --bg: #f5f6f8;
    --surface: #ffffff;
    --border: #e2e5ea;
    --text: #1c1e21;
    --text-muted: #5b6270;
    --text-faint: #8a8f99;
    --accent: #1b4d89;
    --accent-hover: #163d6d;
    --hover-bg: #eef1f5;
    --intro-bg: #f9f9f9;
    --reading-font-size: 16px;
    --guide1-color: #d4a017;
    --guide2-color: #b22222;
    --guide3-color: #1e6fd9;
    --guide5-color: #2f9e44;
    --guide6-color: #7c3aed;
    --guide7-color: #f76707;
    --guide8-color: #0ca678;
    --cameo-accent: #b8860b;
    --analogy-accent: #b5541f;
    /* Couleur de texte lisible sur le fond --guideN-color (bouton
       "Continuer" par signet) - choisie par contraste WCAG mesure (>= 4.5:1)
       sur chaque teinte plutot que blanc partout, certaines etant trop
       claires pour ca (guide1 jaune, guide7 orange...). */
    --guide1-text: #1c1e21;
    --guide2-text: #ffffff;
    --guide3-text: #ffffff;
    --guide5-text: #1c1e21;
    --guide6-text: #ffffff;
    --guide7-text: #1c1e21;
    --guide8-text: #1c1e21;
    /* Couleurs des Continuer FR/TAH accordees aux couvertures de l'accueil
       (bleu marine / vert) plutot que le bleu --accent generique. */
    --continue-french-color: #16305c;
    --continue-french-text: #ffffff;
    --continue-tahitian-color: #1f6f43;
    --continue-tahitian-text: #ffffff;
}

:root[data-text-size="xsmall"] {
    --reading-font-size: 12px;
}

:root[data-text-size="small"] {
    --reading-font-size: 14px;
}

:root[data-text-size="large"] {
    --reading-font-size: 19px;
}

:root[data-text-size="xlarge"] {
    --reading-font-size: 22px;
}

:root[data-text-size="xxlarge"] {
    --reading-font-size: 25px;
}

:root[data-text-size="xxxlarge"] {
    --reading-font-size: 28px;
}

@media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
        --bg: #000000;
        --surface: #1c1f26;
        --border: #2c313a;
        --text: #e8e9ec;
        --text-muted: #9aa1ac;
        --text-faint: #7a8190;
        --accent: #5b9bdb;
        --accent-hover: #7fb3e8;
        --hover-bg: #242832;
        --intro-bg: #20242c;
        --guide1-color: #ffd43b;
        --guide2-color: #ff6b6b;
        --guide3-color: #4dabf7;
    --guide5-color: #51cf66;
    --guide6-color: #9775fa;
    --guide7-color: #ffa94d;
    --guide8-color: #20c997;
    --cameo-accent: #f0c454;
    --analogy-accent: #e8935c;
    /* Toutes ces teintes (mode sombre) sont trop claires pour du texte
       blanc - texte fonce partout ici, contrairement au mode clair ou
       c'est mixte (voir :root). */
    --guide1-text: #1c1e21;
    --guide2-text: #1c1e21;
    --guide3-text: #1c1e21;
    --guide5-text: #1c1e21;
    --guide6-text: #1c1e21;
    --guide7-text: #1c1e21;
    --guide8-text: #1c1e21;
    --continue-french-color: #2c4a7c;
    --continue-french-text: #ffffff;
    --continue-tahitian-color: #3ea86b;
    --continue-tahitian-text: #1c1e21;
    }
}

:root[data-theme="light"] {
    color-scheme: light;
}

:root[data-theme="dark"] {
    color-scheme: dark;
    --bg: #000000;
    --surface: #1c1f26;
    --border: #2c313a;
    --text: #e8e9ec;
    --text-muted: #9aa1ac;
    --text-faint: #7a8190;
    --accent: #5b9bdb;
    --accent-hover: #7fb3e8;
    --hover-bg: #242832;
    --intro-bg: #20242c;
    --guide1-color: #ffd43b;
    --guide2-color: #ff6b6b;
    --guide3-color: #4dabf7;
    --guide5-color: #51cf66;
    --guide6-color: #9775fa;
    --guide7-color: #ffa94d;
    --guide8-color: #20c997;
    --cameo-accent: #f0c454;
    --analogy-accent: #e8935c;
    --guide1-text: #1c1e21;
    --guide2-text: #1c1e21;
    --guide3-text: #1c1e21;
    --guide5-text: #1c1e21;
    --guide6-text: #1c1e21;
    --guide7-text: #1c1e21;
    --guide8-text: #1c1e21;
    --continue-french-color: #2c4a7c;
    --continue-french-text: #ffffff;
    --continue-tahitian-color: #3ea86b;
    --continue-tahitian-text: #1c1e21;
}

* {
    box-sizing: border-box;
}

body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background: var(--bg);
    color: var(--text);
}

h1, h2 {
    color: var(--text);
}

.page {
    max-width: 720px;
    margin: 0 auto;
    padding: 32px 20px 80px;
    position: relative;
}

h1 {
    margin: 0 0 16px;
    padding-right: 52px;
    font-size: 22px;
}

.chapter-title {
    margin: 16px 0 16px;
    font-size: 22px;
    text-align: center;
    color: #4dabff;
}

/* Nom du livre (ex. "1 Nephi"), affiche uniquement sur les pages de
   chapitre du Livre de Mormon, en flux normal (premier enfant de .page,
   meme ligne visuelle que .page-controls qui reste position:absolute a
   cote). padding-right + overflow:hidden reserve l'espace du bouton "..."
   (meme technique que h1 ci-dessus) - jamais de chevauchement quelle que
   soit la largeur d'ecran. clamp() retrecit la taille sur mobile etroit ;
   au-dela, troncature "..." en dernier recours plutot que de risquer un
   depassement sous le bouton. */
.chapter-book-name {
    min-height: 36px;
    display: flex;
    align-items: center;
    margin: 0;
    padding-right: 52px;
    font-size: clamp(15px, 5vw, 22px);
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

/* Rangee de boutons (Accueil, Retour au verset, Chapitre precedent/suivant,
   Discours precedent/suivant, Page precedente/suivante) en bas de page -
   flex-wrap plutot que du texte separe par des "|" : s'enroule proprement
   sur 2 lignes si les 4 boutons ne tiennent pas sur une largeur mobile,
   sans jamais rien couper/masquer, avec des zones de clic confortables. */
nav {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 24px;
}

/* Separateur entre deux chapitres enchaines par le defilement automatique
   infini (cf. setupAutoScrollReading dans script.js) - marque visuellement
   la transition avant le .chapter-book-name/.chapter-title du chapitre
   suivant, injectes juste apres dans le DOM. */
.chapter-chain-separator {
    height: 1px;
    margin: 40px 0 24px;
    background: var(--border);
}

nav a {
    /* grow (remplit l'espace restant sur sa ligne, ex. seul sur une 2e
       ligne = prend toute la largeur) + shrink, base 140px avant
       redistribution - evite les boutons ecrases a l'etroit ou, a
       l'inverse, un bouton isole laissant un grand vide a cote de lui. */
    flex: 1 1 140px;
    padding: 8px 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text);
    text-decoration: none;
    font-size: 14px;
    text-align: center;
    white-space: nowrap;
}

nav a:hover {
    background: var(--hover-bg);
}

.page-controls {
    position: absolute;
    top: 32px;
    right: 20px;
}

/* Bouton unique "..." (rond, 3 points horizontaux) qui regroupe taille du
   texte / signets / theme dans un seul popover - remplace les 2-3 boutons
   separes precedents pour liberer de la place en haut de page (necessaire
   pour .chapter-book-name a gauche). Zone de tap elargie au-dela du cercle
   visible (::before) + touch-action:manipulation pour une reactivite
   tactile maximale. */
.more-menu {
    position: relative;
}

.more-menu-toggle {
    position: relative;
    width: 36px;
    height: 36px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 50%;
    color: var(--text);
    cursor: pointer;
    touch-action: manipulation;
}

.more-menu-toggle::before {
    content: '';
    position: absolute;
    inset: -10px;
}

.more-menu-toggle:hover {
    background: var(--hover-bg);
}

.more-menu-popover {
    position: absolute;
    right: 0;
    top: calc(100% + 8px);
    display: flex;
    flex-direction: column;
    width: min(220px, calc(100vw - 32px));
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 4px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2);
    z-index: 2000;
}

.more-menu-popover[hidden] {
    display: none;
}

.menu-row {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 6px 8px;
    background: none;
    border: none;
    border-radius: 7px;
    color: var(--text);
    font-size: 13px;
    font-family: inherit;
    text-align: left;
    cursor: pointer;
    white-space: nowrap;
}

.menu-row:hover {
    background: var(--hover-bg);
}

.menu-row-icon {
    display: flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 15px;
}

.menu-row-icon svg {
    width: 13px;
    height: 13px;
}

.menu-row-label {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
}

.menu-row-switch {
    position: relative;
    width: 26px;
    height: 15px;
    flex-shrink: 0;
    border-radius: 999px;
    background: var(--border);
    transition: background 0.15s ease;
}

.menu-row-switch::after {
    content: '';
    position: absolute;
    top: 2px;
    left: 2px;
    width: 11px;
    height: 11px;
    border-radius: 50%;
    background: #fff;
    transition: transform 0.15s ease;
}

.menu-row[aria-checked="false"] .menu-row-switch {
    background: var(--border);
}

.menu-row[aria-checked="true"] .menu-row-switch {
    background: #22c55e;
}

.menu-row[aria-checked="true"] .menu-row-switch::after {
    transform: translateX(11px);
}

/* Ligne taille du texte : pas un bouton (contenu non-interactif hormis les
   2 boutons -/+ qu'elle contient), donc pas de curseur pointeur/hover sur
   toute la ligne comme les autres .menu-row. */
.text-size-row {
    cursor: default;
}

.text-size-row:hover {
    background: none;
}

.text-size-stepper {
    display: flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
}

.text-size-step {
    width: 26px;
    height: 26px;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    background: var(--hover-bg);
    border: none;
    border-radius: 6px;
    color: var(--text);
    font-size: 15px;
    font-weight: 600;
    cursor: pointer;
}

.text-size-step:hover:not(:disabled) {
    background: var(--border);
}

.text-size-step:disabled {
    opacity: 0.3;
    cursor: default;
}

.continue-reading {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 0 0 10px;
    padding: 14px 16px;
    background: var(--accent);
    color: #ffffff;
    text-decoration: none;
    border-radius: 8px;
    font-size: 15px;
    font-weight: 500;
}

.continue-reading:hover {
    filter: brightness(0.92);
}

.continue-reading-text {
    flex: 1 1 auto;
    min-width: 0;
    overflow-wrap: break-word;
}

/* Badge de progression (%) - rond bien visible a droite du bouton
   "Continuer", uniquement sur les volumes francais/tahitien (pas les
   guides, pas de notion de total comparable la). */
.continue-reading-badge {
    flex-shrink: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 34px;
    height: 34px;
    padding: 0 6px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.28);
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
}

/* Un Continuer de guide/signet reprend la couleur de son ruban (memes
   variables --guideN-color/--guideN-text que .bookmark-guideN) plutot que
   le bleu generique - le survol (filter, regle ci-dessus) s'applique deja a
   toute couleur sans avoir besoin d'une regle par guide. */
.continue-reading.continue-guide { background: var(--guide1-color); color: var(--guide1-text); }
.continue-reading.continue-guide2 { background: var(--guide2-color); color: var(--guide2-text); }
.continue-reading.continue-guide3 { background: var(--guide3-color); color: var(--guide3-text); }
.continue-reading.continue-guide5 { background: var(--guide5-color); color: var(--guide5-text); }
.continue-reading.continue-guide6 { background: var(--guide6-color); color: var(--guide6-text); }
.continue-reading.continue-guide7 { background: var(--guide7-color); color: var(--guide7-text); }
.continue-reading.continue-guide8 { background: var(--guide8-color); color: var(--guide8-text); }
/* Continuer des volumes francais/tahitien accordes a la couleur de leur
   couverture sur l'accueil (bleu marine / vert) plutot que --accent generique. */
.continue-reading.continue-french { background: var(--continue-french-color); color: var(--continue-french-text); }
.continue-reading.continue-tahitian { background: var(--continue-tahitian-color); color: var(--continue-tahitian-text); }

.volume {
    margin-bottom: 14px;
}

.volume-toggle,
.accordion-button {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    background: var(--surface);
    color: var(--text);
    cursor: pointer;
    text-align: left;
    font: inherit;
    border: 1px solid var(--border);
    border-radius: 8px;
    outline: none;
}

.volume-toggle {
    padding: 14px 16px;
    font-size: 19px;
    font-weight: 600;
}

.accordion-button {
    padding: 12px 16px;
    font-size: 15px;
}

.volume-toggle:hover,
.accordion-button:hover {
    background: var(--hover-bg);
}

.volume-cover {
    flex-shrink: 0;
    width: 52px;
    height: 74px;
    object-fit: cover;
    border-radius: 4px;
    border: 1px solid var(--border);
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.35);
}

.volume-cover-green {
    filter: grayscale(1) sepia(1) hue-rotate(80deg) saturate(2.6) brightness(0.92);
}

.volume-title {
    flex: 1;
    min-width: 0;
}

.volume-toggle .chevron:last-child {
    margin-left: auto;
}

.chevron {
    flex-shrink: 0;
    display: inline-block;
    width: 9px;
    height: 9px;
    border-right: 2px solid var(--text-muted);
    border-bottom: 2px solid var(--text-muted);
    transform: rotate(-45deg);
    transition: transform 0.15s ease;
}

.volume-toggle[aria-expanded="true"] .chevron,
.accordion-button[aria-expanded="true"] .chevron {
    transform: rotate(45deg);
}

.volume-content {
    display: none;
    margin-top: 10px;
}

.volume-content.show {
    display: block;
}

.accordion {
    display: flex;
    flex-direction: column;
    gap: 8px;
}

.accordion-content {
    display: none;
    margin-top: -4px;
    padding: 14px 16px 16px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-top: none;
    border-radius: 0 0 8px 8px;
}

.accordion-content.show {
    display: block;
}

.chapter-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(44px, 1fr));
    gap: 8px;
}

.chapter-link {
    display: flex;
    align-items: center;
    justify-content: center;
    aspect-ratio: 1;
    border-radius: 6px;
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--accent);
    text-decoration: none;
    font-size: 14px;
    font-weight: 500;
}

.chapter-link:hover,
.chapter-link:focus-visible {
    background: var(--accent);
    color: #ffffff;
    border-color: var(--accent);
}

/* Cameos : section autonome, identite visuelle propre (pas les couleurs de
   signet des guides, qui n'ont pas de sens ici puisque rien n'est relie a
   un verset). Cartes/tuiles plutot que la lecture continue des guides. */
.cameo-home-button {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 24px;
    padding: 16px 18px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    text-decoration: none;
    color: var(--text);
    font-weight: 600;
    font-size: 16px;
    transition: border-color 0.15s, background 0.15s;
}

.cameo-home-button:hover,
.cameo-home-button:focus-visible {
    border-color: var(--cameo-accent);
    background: var(--hover-bg);
}

.cameo-home-icon {
    font-size: 22px;
    line-height: 1;
}

.cameo-back {
    margin-bottom: 1em;
}

.cameo-back a {
    color: var(--text-muted);
    text-decoration: none;
    font-size: 14px;
}

.cameo-back a:hover {
    color: var(--accent);
}

.cameo-intro {
    color: var(--text-muted);
    margin-bottom: 1.6em;
    max-width: 60ch;
}

.cameo-category-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 14px;
    max-width: 100%;
}

.cameo-category-tile {
    display: block;
    min-width: 0;
    box-sizing: border-box;
    padding: 20px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    text-decoration: none;
    color: var(--text);
    transition: border-color 0.15s, transform 0.1s;
}

.cameo-category-tile:hover,
.cameo-category-tile:focus-visible {
    border-color: var(--cameo-accent);
}

.cameo-category-tile h3 {
    margin: 0 0 6px;
    color: var(--cameo-accent);
    font-size: 18px;
}

.cameo-category-tile p {
    margin: 0;
    color: var(--text-muted);
    font-size: 14px;
}

.cameo-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
    gap: 10px;
    max-width: 100%;
}

.cameo-tile {
    display: flex;
    align-items: center;
    justify-content: center;
    text-align: center;
    min-width: 0;
    box-sizing: border-box;
    padding: 14px 10px;
    min-height: 56px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    text-decoration: none;
    color: var(--text);
    font-size: 14px;
    font-weight: 500;
}

.cameo-tile:hover,
.cameo-tile:focus-visible {
    border-color: var(--cameo-accent);
    color: var(--cameo-accent);
}

.cameo-content {
    max-width: 68ch;
}

.cameo-content .cameo-subheading {
    margin: 1.8em 0 0.6em;
    padding-top: 1.2em;
    border-top: 1px solid var(--border);
    font-size: 19px;
    color: var(--text);
}

.cameo-content .cameo-subheading:first-child {
    margin-top: 0;
    padding-top: 0;
    border-top: none;
}

.cameo-meta {
    color: var(--text-muted);
    font-size: 13px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    margin: 0 0 0.8em;
}

.cameo-description p,
.cameo-analysis p {
    margin: 0.7em 0;
    line-height: 1.65;
    font-size: var(--reading-font-size);
}

.cameo-fact {
    margin: 1em 0;
    padding: 12px 14px;
    background: var(--intro-bg);
    border-left: 3px solid var(--cameo-accent);
    border-radius: 0 8px 8px 0;
    font-size: var(--reading-font-size);
    line-height: 1.5;
}

/* Conference generale analogie : meme famille visuelle que les cameos (section
   autonome, pas de signet), identite propre via --analogy-accent. */
.analogy-home-button {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 24px;
    padding: 16px 18px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    text-decoration: none;
    color: var(--text);
    font-weight: 600;
    font-size: 16px;
    transition: border-color 0.15s, background 0.15s;
}

.analogy-home-button:hover,
.analogy-home-button:focus-visible {
    border-color: var(--analogy-accent);
    background: var(--hover-bg);
}

.analogy-home-icon {
    font-size: 22px;
    line-height: 1;
}

.analogy-back {
    margin-bottom: 1em;
}

.analogy-back a {
    color: var(--text-muted);
    text-decoration: none;
    font-size: 14px;
}

.analogy-back a:hover {
    color: var(--accent);
}

.analogy-intro {
    color: var(--text-muted);
    margin-bottom: 1.6em;
    max-width: 60ch;
}

.analogy-section-title {
    margin-top: 2em;
}

.analogy-theme-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 12px;
    max-width: 100%;
}

.analogy-theme-tile {
    display: block;
    min-width: 0;
    box-sizing: border-box;
    padding: 16px 18px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    text-decoration: none;
    color: var(--text);
    transition: border-color 0.15s;
}

.analogy-theme-tile:hover,
.analogy-theme-tile:focus-visible {
    border-color: var(--analogy-accent);
}

.analogy-theme-tile h3 {
    margin: 0 0 4px;
    color: var(--analogy-accent);
    font-size: 16px;
}

.analogy-theme-tile p {
    margin: 0;
    color: var(--text-muted);
    font-size: 13px;
}

.analogy-list {
    max-width: 68ch;
}

.analogy-card {
    margin: 0 0 1.4em;
    padding: 16px 18px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-left: 3px solid var(--analogy-accent);
    border-radius: 0 10px 10px 0;
}

.analogy-theme-tag {
    display: inline-block;
    margin-bottom: 0.6em;
    padding: 2px 10px;
    border-radius: 999px;
    background: var(--intro-bg);
    color: var(--analogy-accent);
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.03em;
}

.analogy-meta {
    color: var(--text-muted);
    font-size: 13px;
    margin: 0 0 0.8em;
}

.analogy-text,
.analogy-signif {
    margin: 0.6em 0;
    line-height: 1.6;
    font-size: var(--reading-font-size);
}

.analogy-link {
    display: inline-block;
    margin-top: 0.4em;
    color: var(--analogy-accent);
    text-decoration: none;
    font-size: 14px;
    font-weight: 600;
}

.analogy-link:hover {
    text-decoration: underline;
}

/* Recherche Conference generale analogie */
.analogy-search { margin: 0 0 1.8em; max-width: 68ch; }
.analogy-search-field { position: relative; display: flex; align-items: center; }
.analogy-search-icon { position: absolute; left: 14px; color: var(--text-muted); pointer-events: none; }
.analogy-search-input {
    width: 100%; box-sizing: border-box; min-height: 48px;
    padding: 12px 44px 12px 42px; font: inherit; font-size: 16px;
    color: var(--text); background: var(--surface);
    border: 1px solid var(--border); border-radius: 10px;
    -webkit-appearance: none; appearance: none;
    transition: border-color 0.15s, box-shadow 0.15s;
}
.analogy-search-input::-webkit-search-cancel-button { display: none; }
.analogy-search-input:focus { outline: none; border-color: var(--analogy-accent); box-shadow: 0 0 0 3px rgba(181, 84, 31, 0.18); }
.analogy-search-clear {
    position: absolute; right: 6px; width: 36px; height: 36px; border: 0; border-radius: 8px;
    background: transparent; color: var(--text-muted); font-size: 22px; line-height: 1; cursor: pointer;
}
.analogy-search-clear:hover, .analogy-search-clear:focus-visible { background: var(--hover-bg); color: var(--text); }
.analogy-search-filters { display: flex; flex-wrap: wrap; gap: 8px 16px; margin-top: 10px; font-size: 13px; color: var(--text-muted); }
.analogy-search-filters select {
    margin-left: 4px; padding: 6px 8px; font: inherit; font-size: 13px; color: var(--text);
    background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
}
.analogy-search-status { margin: 10px 0 0; min-height: 1.2em; font-size: 13px; color: var(--text-muted); }
.analogy-search-results { margin-top: 12px; }
.analogy-search-results .analogy-card { margin-bottom: 14px; }
.analogy-search-results mark { background: rgba(181, 84, 31, 0.22); color: inherit; border-radius: 3px; padding: 0 1px; }
.analogy-search-more {
    display: block; width: 100%; min-height: 44px; margin-top: 4px; padding: 10px 16px;
    font: inherit; font-size: 15px; font-weight: 600; color: var(--analogy-accent);
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px; cursor: pointer;
}
.analogy-search-more:hover, .analogy-search-more:focus-visible { border-color: var(--analogy-accent); }
.analogy-search-open { display: inline-block; margin-left: 14px; font-size: 14px; font-weight: 600; color: var(--text-muted); text-decoration: none; }
.analogy-search-open:hover { color: var(--analogy-accent); }

.analogy-talk-title {
    margin-top: 0;
    color: var(--text-muted);
    font-size: 18px;
    font-weight: 500;
}

.verse-container {
    display: flex;
    gap: 16px;
    justify-content: space-between;
    margin-bottom: 10px;
}

.verse-container.introduction {
    background-color: var(--intro-bg);
    font-style: italic;
}

.tahitien, .francais {
    width: 48%;
    font-size: var(--reading-font-size);
}

.verse-fr {
    margin: 0 0 16px;
    line-height: 1.65;
    font-size: var(--reading-font-size);
}

.verse-fr.introduction {
    background-color: var(--intro-bg);
    font-style: italic;
    padding: 10px;
    border-radius: 6px;
}

.nom-christ {
    text-decoration: underline;
    text-decoration-color: #4dabff;
    text-decoration-thickness: 2px;
    text-underline-offset: 3px;
}

.verse-fr sup {
    color: #4dabff;
    font-weight: 600;
    font-size: 0.65em;
    margin-right: 2px;
}

.tah-word,
.en-word,
.tah-date {
    cursor: pointer;
    border-bottom: 1px dotted color-mix(in srgb, var(--accent) 8%, transparent);
}

.tah-word:hover,
.tah-word.active,
.en-word:hover,
.en-word.active,
.tah-date:hover,
.tah-date.active {
    background: var(--hover-bg);
}

.tah-popup {
    --tah-accent: #4dabff;
    position: fixed;
    min-width: 220px;
    max-width: 320px;
    background: #0b0b0f;
    border: 1px solid rgba(255, 255, 255, 0.32);
    border-radius: 18px;
    padding: 16px 18px 14px;
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45);
    font-size: 15px;
    line-height: 1.5;
    color: #f0f0f4;
    z-index: 3000;
}

.tah-popup-arrow {
    position: absolute;
    width: 12px;
    height: 12px;
    background: #0b0b0f;
    border: 1px solid rgba(255, 255, 255, 0.32);
    transform: rotate(45deg);
    border-radius: 2px;
}

.tah-popup-header {
    position: relative;
    padding: 0 30px;
    margin-bottom: 4px;
}

.tah-popup-title {
    text-align: center;
    font-weight: 700;
    font-size: 16px;
    color: #ffffff;
}

.tah-popup-phonetic {
    text-align: center;
    font-style: italic;
    font-size: 13px;
    color: var(--tah-accent);
    margin-top: 2px;
}

.tah-popup-icons {
    position: absolute;
    top: 0;
    right: -6px;
    display: flex;
    align-items: center;
    gap: 4px;
}

.tah-popup-audio-btn,
.tah-popup-info-btn {
    flex-shrink: 0;
    width: 30px;
    height: 30px;
    border: none;
    background: transparent;
    color: var(--tah-accent);
    font-size: 17px;
    line-height: 1;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 0;
}

.tah-popup-audio-btn:active,
.tah-popup-info-btn:active {
    opacity: 0.55;
}

.tah-popup-text {
    text-align: left;
    white-space: pre-line;
}

.tah-popup-cat {
    color: var(--tah-accent);
    font-style: italic;
    font-weight: 600;
}

.tah-popup-definition {
    border-top: 1px solid rgba(255, 255, 255, 0.12);
    margin-top: 10px;
    padding-top: 10px;
    font-size: 13.5px;
    line-height: 1.5;
    color: #c7c7d1;
}

.tah-popup-definition-text {
    white-space: pre-line;
}

.tah-popup-definition-text + .tah-popup-definition-text {
    margin-top: 8px;
    padding-top: 8px;
    border-top: 1px solid rgba(255, 255, 255, 0.1);
}

.tah-popup-definition-source {
    display: block;
    margin-top: 6px;
    font-size: 11px;
    font-style: italic;
    opacity: 0.55;
}

.verse-num-tap {
    cursor: pointer;
    padding: 4px 6px 4px 2px;
    margin: -4px -4px -4px -2px;
}

.translation-pane .verse-num-tap {
    cursor: default;
    pointer-events: none;
}

/* Mode "Traduction" plein ecran (tap sur un numero de verset tahitien) - un
   seul verset a la fois dans 2 panneaux (tahitien/francais) qui defilent en
   synchronisation proportionnelle, cf. script.js openTranslation(). Z-index
   au-dessus du popover "..." (2000) mais SOUS .tah-popup (3000) - la bulle
   de mot doit rester visible par-dessus cette overlay. */
.translation-overlay {
    position: fixed;
    inset: 0;
    z-index: 2500;
    display: flex;
    flex-direction: column;
    background: var(--bg);
    color: var(--text);
}

.translation-header {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 14px 18px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
}

.translation-close {
    background: none;
    border: none;
    color: var(--text);
    font-size: 26px;
    line-height: 1;
    cursor: pointer;
    padding: 4px 6px;
    flex-shrink: 0;
}

.translation-titles {
    min-width: 0;
}

.translation-title {
    font-weight: 700;
    font-size: 18px;
}

.translation-ref {
    color: var(--text-muted);
    font-size: 14px;
}

.translation-body {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
}

.translation-lang-label {
    color: var(--accent);
    font-size: 14px;
    font-weight: 600;
    padding: 10px 18px 0;
    flex-shrink: 0;
}

.translation-pane {
    flex: 1 1 0;
    min-height: 0;
    overflow-y: auto;
    padding: 10px 18px 48px;
    font-size: var(--reading-font-size);
    line-height: 1.65;
    -webkit-mask-image: linear-gradient(to bottom, #000 calc(100% - 48px), transparent);
    mask-image: linear-gradient(to bottom, #000 calc(100% - 48px), transparent);
}

.translation-pane .verse-fr {
    margin: 0;
}

.translation-footer {
    display: flex;
    gap: 10px;
    padding: 14px 18px;
    border-top: 1px solid var(--border);
    flex-shrink: 0;
}

.translation-nav-btn {
    flex: 1;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--surface);
    color: var(--text);
    padding: 12px 14px;
    font-size: 15px;
    cursor: pointer;
    text-align: center;
}

.translation-nav-btn:disabled {
    opacity: 0.4;
    cursor: default;
}

.bookmark {
    text-decoration: none;
    opacity: 0.55;
    display: inline-flex;
    vertical-align: middle;
    touch-action: manipulation;
    -webkit-touch-callout: none;
}

.bookmark:hover,
.bookmark:focus-visible {
    opacity: 1;
}

/* Epingle par appui prolonge 1s (setupBookmarkLongPress) - reste en pleine
   couleur (contour ET interieur rempli, pas juste opacite:1 sur le contour
   creux par defaut) independamment du survol/focus, jusqu'a desactivation
   par le meme geste. Etat par INSTANCE (verset+type), pas par type entier.
   fill en CSS l'emporte sur l'attribut de presentation SVG fill="none" pose
   sur ICON_BOOKMARK - aucun changement de markup necessaire. */
.bookmark.bookmark-pinned {
    opacity: 1;
}

.bookmark.bookmark-pinned svg {
    fill: currentColor;
}

/* Chaque type de signet a sa propre couleur - un futur volume n'a qu'a
   ajouter une regle .bookmark-<cle> ici + une ligne dans BOOKMARK_FILTER_ROWS
   (cote Python), le reste (popover, persistance, isolation) est deja
   generique. */
.bookmark-guide { color: var(--guide1-color); }
.bookmark-guide2 { color: var(--guide2-color); }
.bookmark-guide3 { color: var(--guide3-color); }
.bookmark-guide5 { color: var(--guide5-color); }
.bookmark-guide6 { color: var(--guide6-color); }
.bookmark-guide7 { color: var(--guide7-color); }
.bookmark-guide8 { color: var(--guide8-color); }

html[data-hide-bookmark-guide] .bookmark-guide { display: none; }
html[data-hide-bookmark-guide2] .bookmark-guide2 { display: none; }
html[data-hide-bookmark-guide3] .bookmark-guide3 { display: none; }
html[data-hide-bookmark-guide5] .bookmark-guide5 { display: none; }
html[data-hide-bookmark-guide6] .bookmark-guide6 { display: none; }
html[data-hide-bookmark-guide7] .bookmark-guide7 { display: none; }
html[data-hide-bookmark-guide8] .bookmark-guide8 { display: none; }

/* Chiasmes : etiquette visible seulement si l'interrupteur est active */
.chiasme-icon { color: #4dabff; }
.chiasme-tag {
    display: none;
    font: inherit;
    font-size: 0.72em;
    font-weight: 600;
    letter-spacing: 0.03em;
    color: #4dabff;
    background: transparent;
    border: 1px solid #4dabff;
    border-radius: 999px;
    padding: 1px 8px;
    margin-right: 6px;
    vertical-align: middle;
    cursor: pointer;
    touch-action: manipulation;
}
html[data-show-chiasmes] .chiasme-tag { display: inline-block; }
html[data-show-chiasmes] .chiasme-close { display: block; margin: 0 0 10px; }
.chiasme-struct { margin: 0.6em 0 1.2em; }
.chiasme-struct[hidden], .verse-fr[hidden] { display: none; }
.chiasme-line {
    display: flex;
    gap: 8px;
    margin: 0 0 0.55em calc(var(--lvl, 0) * var(--step, 1.1em));
    line-height: 1.5;
}
.chiasme-letter {
    flex: 0 0 auto;
    min-width: 1.6em;
    font-weight: 700;
    color: #4dabff;
}
.chiasme-pivot .chiasme-text {
    text-decoration: underline;
    text-decoration-color: #4dabff;
    text-decoration-thickness: 2px;
    text-underline-offset: 3px;
}
.chiasme-source { font-size: 0.75em; opacity: 0.6; margin-top: 0.4em; }
/* Couleur par paire (A/A', B/B'...), mots en echo, numeros de verset */
.chiasme-line { border-left: 3px solid var(--pc, #4dabff); padding-left: 8px; }
.chiasme-line .chiasme-letter { color: var(--pc, #4dabff); }
.chiasme-c0 { --pc: #e8a33d; } .chiasme-c1 { --pc: #4fbf85; } .chiasme-c2 { --pc: #c776d6; }
.chiasme-c3 { --pc: #e06b6b; } .chiasme-c4 { --pc: #3fb8c2; } .chiasme-c5 { --pc: #9c8cf0; }
.chiasme-c6 { --pc: #c2a93a; } .chiasme-c7 { --pc: #e889ad; }
.chiasme-echo { font-weight: 700; color: var(--pc, inherit); }
.chiasme-vnum { font-size: 0.7em; opacity: 0.65; margin-right: 2px; font-weight: 600; }
.chiasme-ctx { border-left-color: transparent; opacity: 0.45; font-style: italic; }

/* Volume 7 (Verse by Verse) : survol de chapitre/plage sans verset precis
   (pas de signet dessus) et libelle "Note"/"Notes" fusionne dans l'entree -
   juste une distinction visuelle legere, le reste vient du style generique
   .guide-content p. */
.vv-overview {
    margin-bottom: 1em;
    padding-bottom: 1em;
    border-bottom: 1px solid var(--border);
}
.vv-overview-label {
    font-style: italic;
    opacity: 0.75;
}
.vv-note-label {
    font-weight: 600;
    opacity: 0.7;
    margin-top: 0.75em;
}


.guide-content {
    overflow-wrap: break-word;
    word-break: break-word;
}

/* Question du guide Start to Finish - meme rouge que les citations
   surlignees du guide Gospel Doctrine (voir .bookmark-guide2). */
.commentary-head {
    color: var(--guide2-color);
    font-weight: bold;
}

.guide-content h4.student-manual-head {
    color: var(--guide5-color);
    font-weight: bold;
    margin-bottom: 0.4em;
}

.guide-content h4.evidence-head {
    color: var(--guide7-color);
    font-weight: bold;
    margin-bottom: 0.4em;
}

.guide-content p.evidence-abstract {
    color: var(--text-muted);
    font-style: italic;
}

/* Source BOM Evidence (scripturecentral.org) : beaucoup de citations ont
   une couleur de texte figee en inline style (souvent noir/#000000, copie
   depuis Word/Google Docs) - illisible en mode sombre bien que correcte en
   mode clair. Neutralise uniquement en mode sombre (inherit = couleur du
   theme), jamais touche au mode clair qui affiche deja ces citations
   correctement. */
@media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) .guide-content[data-volume-key="guide7"] [style*="color"] {
        color: inherit !important;
    }
}

:root[data-theme="dark"] .guide-content[data-volume-key="guide7"] [style*="color"] {
    color: inherit !important;
}

.guide-content figure {
    margin: 1em 0;
}

.guide-content img {
    max-width: 100%;
    height: auto;
    display: block;
    margin: 0 auto;
}

.guide-content figcaption {
    font-size: 13px;
    color: var(--text-muted);
    text-align: center;
    margin-top: 0.4em;
}

/* Citations etendues de Start to Finish (guide2, Extended_Content_1) -
   reproduit le cadre "BOOKSHELF EXTENDED CONTENT" de la source (bordure +
   fond teinte turquoise/rgb(92,195,176), bandeau texte plutot que l'image
   source 2800px, trop large pour un rendu net a toute largeur d'ecran). */
.guide2-extended {
    position: relative;
    display: block;
    margin: 15px 0 20px;
    padding: 34px 20px 20px;
    border: 2px solid rgb(92, 195, 176);
    border-radius: 10px;
    background-color: rgba(92, 195, 176, 0.1);
}

.guide2-extended::before {
    content: "Bookshelf Extended Content";
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    background: rgb(92, 195, 176);
    color: #fff;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1.5px;
    text-transform: uppercase;
    text-align: center;
    padding: 4px 0;
    border-radius: 7px 7px 0 0;
}

.guide-content ul.footnotes {
    list-style: none;
    padding-left: 0;
    margin-top: 1.5em;
    padding-top: 1em;
    border-top: 1px solid var(--border);
    font-size: 13px;
    color: var(--text-muted);
}

.guide-content ul.footnotes li {
    margin-bottom: 0.6em;
}

.conf-session {
    margin: 0 0 4px;
    font-size: 13px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.03em;
}

.conf-speaker {
    margin: 0 0 16px;
    font-size: 15px;
    color: var(--text-muted);
}

.guide-content.isolated .guide-entry {
    display: none;
}

.guide-content.isolated .guide-entry.target {
    display: block;
}

.entry-card-controls {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin: 16px 0 24px;
}

.entry-card-nav {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
}

.entry-card-counter {
    font-size: 13px;
    color: var(--text-muted);
}

.entry-card-actions {
    display: flex;
    gap: 8px;
}

.entry-card-nav button,
.entry-card-actions button {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--bg);
    color: var(--accent);
    font: inherit;
    font-size: 18px;
    line-height: 1;
    cursor: pointer;
}

.entry-card-nav button:hover,
.entry-card-actions button:hover {
    background: var(--hover-bg);
}

.entry-card-actions button.copied {
    color: #4ade80;
    border-color: #4ade80;
}

.entry-card-actions button.refs-toggle-btn {
    position: relative;
    font-size: 15px;
    letter-spacing: 0.02em;
}

.entry-card-actions button.refs-toggle-btn.active {
    color: var(--text-faint);
}

.entry-card-actions button.refs-toggle-btn.active::after {
    content: '';
    position: absolute;
    left: 18%;
    right: 18%;
    top: 50%;
    height: 2px;
    background: currentColor;
    transform: rotate(-12deg);
}

.entry-card-nav button:disabled {
    opacity: 0.4;
    cursor: default;
}

.toast {
    position: fixed;
    left: 50%;
    bottom: 24px;
    transform: translateX(-50%);
    background: #1c1e21;
    color: #ffffff;
    padding: 10px 16px;
    border-radius: 8px;
    font-size: 14px;
    opacity: 0;
    transition: opacity 0.2s ease;
    pointer-events: none;
    z-index: 1000;
}

.toast.show {
    opacity: 1;
}

.guide-content h4,
.guide-content h3.conf-subhead {
    margin: 1.4em 0 0.4em;
    font-size: var(--reading-font-size);
    color: var(--accent);
}

/* Gospel Doctrine (data-volume-key="guide") : ses <h4> viennent tels quels
   de la source (titres de citation) et suivaient jusqu'ici le bleu generique
   .guide-content h4 au lieu de la couleur de son propre signet - l'attribut
   ajoute juste assez de specificite pour gagner sur la regle generique
   ci-dessus sans toucher aux autres guides (guide2 a deja sa
   propre classe plus specifique, guide3 n'utilise pas de <h4>). */
.guide-content[data-volume-key="guide"] h4 {
    color: var(--guide1-color);
}

/* La source Gospel Doctrine surligne des extraits de versets en rouge
   (<font color="#b22222">, code d'origine) - recolore en or pour rester
   fidele a la couleur du signet de CE guide plutot que le rouge de
   Start to Finish, qui n'avait ete choisi que par coincidence avec ce
   rouge deja present dans cette source (voir .commentary-head). */
.guide-content[data-volume-key="guide"] font[color] {
    color: var(--guide1-color) !important;
}

.guide-content p {
    margin: 0.7em 0;
    line-height: 1.6;
    font-size: var(--reading-font-size);
}

.guide-content p.Indent1,
.guide-content [style*="margin-left"],
.guide-content blockquote {
    margin-left: 0 !important;
    padding-left: 1em;
    border-left: 3px solid var(--border);
}

.guide-content ol, .guide-content ul {
    padding-left: 1.4em;
}

.guide-content a {
    color: var(--accent);
    overflow-wrap: break-word;
}

.guide-content table {
    width: 100%;
    border-collapse: collapse;
    display: block;
    overflow-x: auto;
    margin: 1em 0;
}

.guide-content th, .guide-content td {
    border: 1px solid var(--border);
    padding: 6px 8px;
    text-align: left;
}

@media (max-width: 640px) {
    .page {
        padding: 20px 10px 60px;
    }

    .page-controls {
        top: 20px;
        right: 10px;
    }

    .volume-toggle {
        font-size: 17px;
        padding: 12px 14px;
    }

    .chapter-grid {
        grid-template-columns: repeat(auto-fill, minmax(40px, 1fr));
    }

    .verse-container {
        gap: 8px;
        font-size: 14px;
    }

    .bookmark svg {
        width: 28px;
        height: 28px;
    }

    .continue-reading-badge {
        min-width: 40px;
        height: 40px;
        font-size: 14px;
    }

    .chapter-book-name {
        min-height: 44px;
        padding-right: 58px;
        font-size: clamp(14px, 5.5vw, 20px);
    }

    h1 {
        min-height: 44px;
        display: flex;
        align-items: center;
        padding-right: 58px;
    }

    .more-menu-toggle {
        width: 44px;
        height: 44px;
    }

    .more-menu-toggle svg {
        width: 22px;
        height: 22px;
    }

    .more-menu-popover {
        width: min(260px, calc(100vw - 32px));
    }

    .menu-row {
        padding: 10px 12px;
        gap: 10px;
        font-size: 16px;
    }

    .menu-row-icon svg {
        width: 18px;
        height: 18px;
    }

    .menu-row-icon {
        font-size: 18px;
        width: 18px;
    }

    .menu-row-switch {
        width: 40px;
        height: 22px;
    }

    .menu-row-switch::after {
        top: 3px;
        left: 3px;
        width: 16px;
        height: 16px;
    }

    .menu-row[aria-checked="true"] .menu-row-switch::after {
        transform: translateX(18px);
    }

    .text-size-step {
        width: 34px;
        height: 34px;
        font-size: 19px;
    }
}

/* Audit mobile mesure (puppeteer 320/360/412) : toute cible tactile >= 44px
   (norme Apple/Google) et aucun texte < 12px. S'applique sous 640px ET sur
   tout ecran tactile (iPad > 640px de large). Place en dernier pour gagner
   sur les regles precedentes de meme specificite. */
@media (max-width: 640px), (pointer: coarse) {
    .text-size-step {
        width: 44px;
        height: 44px;
        font-size: 20px;
    }

    .text-size-stepper {
        gap: 8px;
    }

    .menu-row {
        min-height: 44px;
    }

    .more-menu-popover {
        width: min(292px, calc(100vw - 24px));
    }

    .chapter-grid {
        gap: 10px;
    }

    nav a {
        display: flex;
        align-items: center;
        justify-content: center;
        min-height: 44px;
        padding: 10px 12px;
    }

    .cameo-back a,
    .analogy-back a,
    .analogy-link {
        display: inline-flex;
        align-items: center;
        min-height: 44px;
    }

    .cameo-back,
    .analogy-back {
        margin-bottom: 0.4em;
    }

    .analogy-link {
        margin-top: 0;
    }

    .bookmark {
        position: relative;
    }

    .bookmark::before {
        content: '';
        position: absolute;
        inset: -8px;
    }

    .verse-fr sup {
        font-size: max(0.65em, 12px);
    }

    .verse-num-tap {
        padding-top: 12px;
        padding-bottom: 12px;
        margin-top: -12px;
        margin-bottom: -12px;
    }

    .tah-popup-audio-btn,
    .tah-popup-info-btn {
        position: relative;
    }

    .tah-popup-audio-btn::before,
    .tah-popup-info-btn::before {
        content: '';
        position: absolute;
        inset: -7px -2px;
    }

    .translation-close {
        min-width: 44px;
        min-height: 44px;
    }

    .translation-nav-btn {
        min-height: 48px;
    }

    .entry-card-nav button,
    .entry-card-actions button {
        min-height: 44px;
    }
}

/* Passe de lisibilite visible : echelle unique d'espacements (8/12/16/24) et
   de coins (12px blocs/boutons, 999px pastilles), textes de boutons et bulle
   de traduction plus grands. Place en dernier pour gagner sur les regles
   precedentes (y compris @media max-width:640px). */
.volume { margin-bottom: 16px; }

.volume-toggle {
    gap: 14px;
    padding: 16px 18px;
    font-size: 20px;
    border-radius: 12px;
}

.accordion-button {
    padding: 14px 18px;
    font-size: 17px;
    border-radius: 12px;
}

.volume-cover {
    width: 60px;
    height: 86px;
    border-radius: 6px;
}

.volume-content { margin-top: 12px; }

.accordion { gap: 10px; }

.accordion-content { margin-top: -10px; }

.accordion-button[aria-expanded="true"] {
    border-bottom-left-radius: 0;
    border-bottom-right-radius: 0;
}

.accordion-content {
    padding: 16px 18px 18px;
    border-radius: 0 0 12px 12px;
}

.continue-reading {
    gap: 12px;
    margin: 0 0 12px;
    padding: 16px 18px;
    font-size: 17px;
    border-radius: 12px;
}

.continue-reading-badge {
    min-width: 44px;
    height: 44px;
    font-size: 15px;
}

.chapter-grid {
    grid-template-columns: repeat(auto-fill, minmax(48px, 1fr));
    gap: 12px;
}

.chapter-link {
    border-radius: 10px;
    font-size: 17px;
}

.cameo-home-button,
.analogy-home-button {
    padding: 18px 20px;
    border-radius: 12px;
    font-size: 17px;
}

.cameo-category-tile,
.analogy-theme-tile,
.analogy-card {
    border-radius: 12px;
}

.cameo-tile {
    min-height: 60px;
    border-radius: 12px;
    font-size: 15px;
}

nav a {
    min-height: 48px;
    padding: 12px 16px;
    border-radius: 12px;
    font-size: 16px;
}

.more-menu-popover { border-radius: 12px; }

.menu-row { font-size: 16px; }

/* Bulle de traduction tahitien : nettement plus grande et lisible. */
.tah-popup {
    min-width: 240px;
    max-width: min(380px, calc(100vw - 24px));
    padding: 20px 22px 18px;
    border-radius: 20px;
    font-size: 18px;
    line-height: 1.55;
}

.tah-popup-header { padding: 0 44px; margin-bottom: 8px; }

.tah-popup-title { font-size: 22px; }

.tah-popup-phonetic { font-size: 16px; margin-top: 4px; }

.tah-popup-icons { right: -12px; top: -6px; gap: 0; }

.tah-popup-audio-btn,
.tah-popup-info-btn {
    width: 44px;
    height: 44px;
    font-size: 22px;
}

.tah-popup-definition {
    margin-top: 12px;
    padding-top: 12px;
    font-size: 16px;
    line-height: 1.55;
}

.tah-popup-definition-source { font-size: 13px; }
'''

write('styles.css', css_content)

# ---------------------------------------------------------------------------
# JS
# ---------------------------------------------------------------------------

js_content = '''
(function() {
    var stored = localStorage.getItem('bukaAMoromona:theme');
    if (stored === 'light' || stored === 'dark') {
        document.documentElement.setAttribute('data-theme', stored);
    }
    var storedSize = localStorage.getItem('bukaAMoromona:textSize');
    var validSizes = ['xsmall', 'small', 'large', 'xlarge', 'xxlarge', 'xxxlarge'];
    if (validSizes.indexOf(storedSize) !== -1) {
        document.documentElement.setAttribute('data-text-size', storedSize);
    }
    // Etat cache/affiche de chaque type de signet, generique : un futur type
    // de signet (nouveau volume, nouvelle couleur) n'a besoin d'aucun ajout
    // ici, seule sa cle localStorage suffit a le faire reconnaitre.
    for (var bmI = 0; bmI < localStorage.length; bmI++) {
        var bmK = localStorage.key(bmI);
        if (bmK && bmK.indexOf('bukaAMoromona:hideBookmark:') === 0) {
            if (localStorage.getItem(bmK) === '1') {
                document.documentElement.setAttribute('data-hide-bookmark-' + bmK.slice('bukaAMoromona:hideBookmark:'.length), '');
            }
        }
    }
    if (localStorage.getItem('bukaAMoromona:showChiasmes') === '1') {
        document.documentElement.setAttribute('data-show-chiasmes', '');
    }
})();

document.addEventListener('DOMContentLoaded', function() {
    var moreMenuToggle = document.querySelector('.more-menu-toggle');
    var moreMenuPopover = document.getElementById('more-menu-popover');
    if (moreMenuToggle && moreMenuPopover) {
        moreMenuToggle.addEventListener('click', function(event) {
            event.stopPropagation();
            moreMenuPopover.hidden = !moreMenuPopover.hidden;
            moreMenuToggle.setAttribute('aria-expanded', moreMenuPopover.hidden ? 'false' : 'true');
        });
        document.addEventListener('click', function(event) {
            if (!moreMenuPopover.hidden && !moreMenuPopover.contains(event.target) && !moreMenuToggle.contains(event.target)) {
                moreMenuPopover.hidden = true;
                moreMenuToggle.setAttribute('aria-expanded', 'false');
            }
        });
    }

    // Interrupteur "Chiasmes" (desactive par defaut) + clic sur une
    // etiquette : bascule versets <-> structure A/B/.../B'/A'.
    var chiasmeRow = document.querySelector('[data-chiasme-toggle]');
    if (chiasmeRow) {
        var syncChiasme = function() {
            chiasmeRow.setAttribute('aria-checked', localStorage.getItem('bukaAMoromona:showChiasmes') === '1' ? 'true' : 'false');
        };
        syncChiasme();
        chiasmeRow.addEventListener('click', function() {
            if (localStorage.getItem('bukaAMoromona:showChiasmes') === '1') {
                localStorage.removeItem('bukaAMoromona:showChiasmes');
                document.documentElement.removeAttribute('data-show-chiasmes');
                [].slice.call(document.querySelectorAll('.chiasme-struct')).forEach(function(st) {
                    if (!st.hidden) { toggleChiasme(st); }
                });
            } else {
                localStorage.setItem('bukaAMoromona:showChiasmes', '1');
                document.documentElement.setAttribute('data-show-chiasmes', '');
            }
            syncChiasme();
        });
    }
    function toggleChiasme(st) {
        var open = st.hidden;
        st.hidden = !open;
        st.getAttribute('data-chiasme-verses').split(' ').forEach(function(id) {
            var v = document.getElementById(id);
            if (v) { v.hidden = open; }
        });
        if (!open) {
            var first = document.getElementById(st.getAttribute('data-chiasme-verses').split(' ')[0]);
            if (first) { first.scrollIntoView({block: 'nearest'}); }
        }
    }
    document.addEventListener('click', function(event) {
        var tag = event.target.closest ? event.target.closest('.chiasme-tag') : null;
        if (!tag) { return; }
        event.preventDefault();
        var st = document.getElementById('chiasme-' + tag.getAttribute('data-chiasme-id'));
        if (st) { toggleChiasme(st); }
    });

    [].slice.call(document.querySelectorAll('[data-bookmark-key]')).forEach(function(row) {
        var key = row.getAttribute('data-bookmark-key');
        var storageKey = 'bukaAMoromona:hideBookmark:' + key;
        var attr = 'data-hide-bookmark-' + key;
        var sync = function() {
            row.setAttribute('aria-checked', localStorage.getItem(storageKey) === '1' ? 'false' : 'true');
        };
        sync();
        row.addEventListener('click', function() {
            if (localStorage.getItem(storageKey) === '1') {
                localStorage.removeItem(storageKey);
                document.documentElement.removeAttribute(attr);
            } else {
                localStorage.setItem(storageKey, '1');
                document.documentElement.setAttribute(attr, '');
            }
            sync();
        });
    });

    // Appui prolonge 1s sur un signet (.bookmark) -> l'epingle en pleine
    // couleur en permanence (data-bookmark-id sert de cle localStorage),
    // par INSTANCE (verset+type), pas par type entier - un 2e appui de 1s
    // desepingle. Un tap COURT continue de naviguer normalement vers le
    // guide (comportement du lien inchange) : seul un appui qui atteint le
    // seuil de 1s marque longPressFired, lu par le handler "click" en
    // phase de capture pour annuler UNIQUEMENT cette navigation-la.
    (function setupBookmarkLongPress() {
        var PINNED_KEY = 'bukaAMoromona:pinnedBookmarks';
        var pinned = {};
        try { pinned = JSON.parse(localStorage.getItem(PINNED_KEY)) || {}; } catch (e) {}
        function applyPinnedIn(root) {
            [].slice.call(root.querySelectorAll('.bookmark[data-bookmark-id]')).forEach(function(el) {
                if (pinned[el.getAttribute('data-bookmark-id')]) el.classList.add('bookmark-pinned');
            });
        }
        applyPinnedIn(document);
        // Rappelee par le defilement automatique infini (cf.
        // setupAutoScrollReading) sur chaque chapitre injecte apres coup -
        // sans ca un signet deja epingle apparaitrait "non epingle" tant
        // qu'on ne le retape pas.
        window.__bukaApplyPinnedBookmarks = applyPinnedIn;

        var LONG_PRESS_MS = 1000;
        var MOVE_TOLERANCE = 10;
        var timer = null;
        var startX = 0;
        var startY = 0;
        var longPressFired = false;

        var cancelTimer = function() {
            if (timer) { clearTimeout(timer); timer = null; }
        };

        document.addEventListener('pointerdown', function(event) {
            var el = event.target.closest && event.target.closest('.bookmark[data-bookmark-id]');
            if (!el) return;
            startX = event.clientX;
            startY = event.clientY;
            longPressFired = false;
            cancelTimer();
            timer = setTimeout(function() {
                timer = null;
                longPressFired = true;
                var id = el.getAttribute('data-bookmark-id');
                if (pinned[id]) {
                    delete pinned[id];
                    el.classList.remove('bookmark-pinned');
                } else {
                    pinned[id] = 1;
                    el.classList.add('bookmark-pinned');
                }
                try { localStorage.setItem(PINNED_KEY, JSON.stringify(pinned)); } catch (e) {}
            }, LONG_PRESS_MS);
        });

        document.addEventListener('pointermove', function(event) {
            if (!timer) return;
            var dx = event.clientX - startX;
            var dy = event.clientY - startY;
            if (Math.sqrt(dx * dx + dy * dy) > MOVE_TOLERANCE) cancelTimer();
        });

        document.addEventListener('pointerup', cancelTimer);
        document.addEventListener('pointercancel', cancelTimer);

        document.addEventListener('click', function(event) {
            var el = event.target.closest && event.target.closest('.bookmark[data-bookmark-id]');
            if (el && longPressFired) {
                event.preventDefault();
                longPressFired = false;
            }
        }, true);

        document.addEventListener('contextmenu', function(event) {
            if (event.target.closest && event.target.closest('.bookmark[data-bookmark-id]')) {
                event.preventDefault();
            }
        });
    })();

    // Defilement automatique (pages de chapitre LdM FR/TAH + guides
    // d'etude) : entierement gestuel, AUCUN element visuel a l'ecran (ni
    // bouton ni header - 3 essais precedents avec un bouton flottant
    // toujours juges genants par l'utilisateur, cf. memoire du projet).
    // Reglage global unique, allume/eteint UNIQUEMENT depuis le menu "..."
    // de la page Bibliotheque (index.html, AUTO_SCROLL_MENU_ROW) - jamais
    // depuis les pages de lecture elles-memes - et persistant en
    // localStorage : une fois active, s'applique automatiquement a
    // n'importe quelle page de lecture ouverte/rechargee ensuite, sans
    // reglage par page. Tant qu'il est actif sur une page de lecture :
    // tap a 2 doigts (tap simultane, pas un appui prolonge) = bascule
    // demarrer/pause dans les deux sens ; tap simple a 1 doigt = avance
    // d'un cran de vitesse, deux taps successifs rapproches = recule d'un
    // cran - UNIQUEMENT pendant que ca defile deja, ne demarre plus rien
    // tout seul (le demarrage passe exclusivement par le geste a 2
    // doigts). Le tap-to-translate est desactive en parallele (cf. le
    // garde ajoute autour de l'appel setupTapToTranslate) puisque tout
    // tap sert desormais a piloter le defilement.
    (function setupAutoScrollReading() {
        if (localStorage.getItem('bukaAMoromona:autoScrollMode') !== '1') return;
        var chapterRoot = document.querySelector('.verses-fr, .verses-tah, .guide-content');
        if (!chapterRoot) return;

        // Enchainement automatique sur le chapitre suivant (Livre de Mormon
        // fr/tah uniquement, jamais les guides) une fois le bas de la page
        // atteint, au lieu de s'arreter - cf. data-next-chapter-href pose
        // par generate_pages.py (BOM_CHAPTER_GLOBAL_INDEX/bom_next_chapter_
        // file), qui traverse aussi les limites de livre (1 Nephi 22 -> 2
        // Nephi 1). Le <nav> (Chapitre precedent/suivant/Accueil) de la
        // page d'origine est masque tant que ce mode est actif : redondant
        // une fois l'enchainement automatique en place, et ses liens
        // deviendraient trompeurs des qu'on a defile au-dela.
        var chainingEnabled = chapterRoot.matches('.verses-fr, .verses-tah');
        var navEl = chainingEnabled ? document.querySelector('nav') : null;
        if (navEl) navEl.style.display = 'none';
        var chapterBlocks = [{ el: chapterRoot, href: location.pathname, title: document.title }];
        var activeChapterIdx = 0;
        var nextChapterHref = chainingEnabled ? (chapterRoot.getAttribute('data-next-chapter-href') || null) : null;
        var fetchingNextChapter = false;

        function preloadNextChapterIfNeeded() {
            if (!chainingEnabled || fetchingNextChapter || !nextChapterHref) return;
            if (maxScroll() - scrollPos > window.innerHeight * 3) return;
            fetchingNextChapter = true;
            var hrefToFetch = nextChapterHref;
            fetch(hrefToFetch).then(function(response) {
                return response.text();
            }).then(function(htmlText) {
                var doc = new DOMParser().parseFromString(htmlText, 'text/html');
                var newRoot = doc.querySelector('.verses-fr, .verses-tah');
                if (!newRoot) { nextChapterHref = null; fetchingNextChapter = false; return; }
                var bookNameEl = doc.querySelector('.chapter-book-name');
                var chapterTitleEl = doc.querySelector('.chapter-title');
                var frag = document.createDocumentFragment();
                var separator = document.createElement('div');
                separator.className = 'chapter-chain-separator';
                frag.appendChild(separator);
                if (bookNameEl) frag.appendChild(document.importNode(bookNameEl, true));
                if (chapterTitleEl) frag.appendChild(document.importNode(chapterTitleEl, true));
                var importedRoot = document.importNode(newRoot, true);
                frag.appendChild(importedRoot);
                navEl.parentNode.insertBefore(frag, navEl);
                if (window.__bukaApplyPinnedBookmarks) window.__bukaApplyPinnedBookmarks(importedRoot);
                chapterBlocks.push({ el: importedRoot, href: hrefToFetch, title: doc.title });
                nextChapterHref = importedRoot.getAttribute('data-next-chapter-href') || null;
                fetchingNextChapter = false;
            }).catch(function() {
                // Nouvelle tentative a la frame suivante, avec un court
                // delai pour ne pas marteler le reseau en cas de panne.
                setTimeout(function() { fetchingNextChapter = false; }, 1000);
            });
        }

        function updateActiveChapter() {
            if (chapterBlocks.length < 2) return;
            var HEADER_OFFSET = 100;
            var newActiveIdx = 0;
            for (var i = 0; i < chapterBlocks.length; i++) {
                if (chapterBlocks[i].el.getBoundingClientRect().top <= HEADER_OFFSET) newActiveIdx = i;
                else break;
            }
            if (newActiveIdx === activeChapterIdx) return;
            activeChapterIdx = newActiveIdx;
            var active = chapterBlocks[activeChapterIdx];
            if (window.history && window.history.replaceState) history.replaceState(null, '', active.href);
            document.title = active.title;
            if (window.__bukaSetActiveReadingTrack) window.__bukaSetActiveReadingTrack(active.el);
        }

        // Echelle progressive (plus de crans, increments doux) plutot que
        // les 4 paliers d'origine a gros ecarts (8/10/15/30, saut de 15
        // entre les 2 derniers) - demande explicite de l'utilisateur.
        var SPEEDS_PX_S = [6, 8, 10, 13, 16, 20, 25, 30];
        var TWO_FINGER_TAP_MAX_MS = 400;
        var CLICK_SUPPRESS_MS = 500;
        var DOUBLE_TAP_MS = 350;
        var MOVE_TOLERANCE = 10;
        // Elements qui doivent garder leur propre comportement de tap -
        // navigation, signets (appui long deja dedie a l'epinglage,
        // setupBookmarkLongPress plus haut), menu, mode Traduction plein
        // ecran (verse-num-tap) - tout le reste (y compris les mots
        // tahitiens, desormais libres puisque le tap-to-translate est
        // desactive) sert a piloter le defilement.
        var GESTURE_EXCLUDE = '.verse-num-tap, .bookmark, .more-menu, a, button, input, select, textarea';
        var SPEED_INDEX_KEY = 'bukaAMoromona:autoScrollSpeedIndex';

        // Persistee (comme le reste des reglages du site) pour rester la
        // meme d'une page/session a l'autre - ne revient plus a l'index 0
        // a chaque ouverture. Clamp au cas ou SPEEDS_PX_S changerait de
        // taille plus tard (evite un index hors bornes).
        var speedIndex = (function() {
            var v = parseInt(localStorage.getItem(SPEED_INDEX_KEY), 10);
            return (isNaN(v) || v < 0 || v >= SPEEDS_PX_S.length) ? 0 : v;
        })();
        var playing = false;
        var rafId = null;
        var scrollPos = 0;
        var lastTime = null;

        function maxScroll() {
            return Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
        }

        function step(ts) {
            if (!playing) return;
            // Resynchronisation si un scroll manuel a eu lieu entre-temps -
            // comparaison directe au debut de chaque frame plutot qu'un
            // flag pose par l'evenement scroll (timing/coalescence pas
            // fiable, cf. incident Journal Ariinui deja documente).
            if (Math.abs(window.scrollY - scrollPos) > 1) {
                scrollPos = window.scrollY;
            }
            if (lastTime !== null) {
                // Position flottante maintenue a part (jamais relue depuis
                // window.scrollY pour l'increment) - un increment applique
                // directement sur un scroll entier perdrait les fractions
                // de pixel a chaque frame (arrondi navigateur).
                scrollPos += SPEEDS_PX_S[speedIndex] * (ts - lastTime) / 1000;
                var max = maxScroll();
                if (scrollPos >= max) {
                    window.scrollTo(0, max);
                    if (chainingEnabled) preloadNextChapterIfNeeded();
                    // Chapitre suivant deja annonce (data-next-chapter-href)
                    // mais pas encore appende au DOM (fetch en cours ou pas
                    // encore declenche) - on patiente ici, playing reste
                    // true, plutot que de s'arreter : max grandira des que
                    // le fetch aboutit et la lecture reprendra seule. Arret
                    // reel seulement si le chainage est desactive (guides)
                    // ou en toute fin de Moroni (nextChapterHref null).
                    if (!chainingEnabled || !nextChapterHref) {
                        playing = false;
                        return;
                    }
                } else {
                    window.scrollTo(0, scrollPos);
                    if (chainingEnabled) preloadNextChapterIfNeeded();
                }
                if (chainingEnabled) updateActiveChapter();
            }
            lastTime = ts;
            rafId = requestAnimationFrame(step);
        }

        function play() {
            if (playing) return;
            if (maxScroll() - window.scrollY < 2) return;
            playing = true;
            lastTime = null;
            scrollPos = window.scrollY;
            rafId = requestAnimationFrame(step);
        }

        function pause() {
            if (!playing) return;
            playing = false;
            if (rafId) cancelAnimationFrame(rafId);
            rafId = null;
        }

        // Geste play/pause a 2 doigts (tap simultane, pas un appui
        // prolonge) - Pointer Events emet un pointerdown distinct par
        // doigt en multi-touch, donc on suit chaque pointeur actif par
        // son pointerId. Des que le 2e doigt se pose, la fenetre de
        // detection s'arme ; si les deux se relevent rapidement (<
        // TWO_FINGER_TAP_MAX_MS) sans deplacement notable (ecarte un
        // pincer-zoomer ou un scroll a 2 doigts), on bascule play/pause -
        // un seul geste pour demarrer ET arreter, jamais deux gestes
        // distincts comme la version precedente (appui long).
        var activePointers = {};
        var twoFingerArmedAt = null;
        var twoFingerMoved = false;
        var twoFingerTriggered = false;
        var suppressClickUntil = 0;

        function activeCount() {
            return Object.keys(activePointers).length;
        }

        document.addEventListener('pointerdown', function(event) {
            if (event.target.closest && event.target.closest(GESTURE_EXCLUDE)) return;
            activePointers[event.pointerId] = { x: event.clientX, y: event.clientY };
            if (activeCount() === 2) {
                twoFingerArmedAt = Date.now();
                twoFingerMoved = false;
                twoFingerTriggered = false;
            }
        });

        document.addEventListener('pointermove', function(event) {
            var p = activePointers[event.pointerId];
            if (!p) return;
            var dx = event.clientX - p.x;
            var dy = event.clientY - p.y;
            if (Math.sqrt(dx * dx + dy * dy) > MOVE_TOLERANCE) twoFingerMoved = true;
        });

        function releasePointer(event) {
            var wasTwoFinger = activeCount() === 2;
            delete activePointers[event.pointerId];
            if (wasTwoFinger && !twoFingerMoved && !twoFingerTriggered && twoFingerArmedAt !== null &&
                (Date.now() - twoFingerArmedAt) < TWO_FINGER_TAP_MAX_MS) {
                twoFingerTriggered = true;
                // Un "click" synthetique peut malgre tout suivre un tap
                // multi-doigts selon le navigateur - ignore-le une fois
                // pour ne pas AUSSI cycler la vitesse en meme temps que
                // le play/pause.
                suppressClickUntil = Date.now() + CLICK_SUPPRESS_MS;
                if (playing) pause(); else play();
            }
            if (activeCount() === 0) {
                twoFingerArmedAt = null;
                twoFingerMoved = false;
                twoFingerTriggered = false;
            }
        }

        document.addEventListener('pointerup', releasePointer);
        document.addEventListener('pointercancel', releasePointer);

        // Tap a 1 doigt : reste dedie au changement de vitesse pendant
        // que ca defile deja - ne demarre plus rien tout seul, le
        // demarrage passe desormais exclusivement par le geste a 2
        // doigts ci-dessus. Un tap simple avance d'un cran (applique
        // apres un court delai, le temps de voir si un 2e tap suit) ;
        // deux taps rapproches (< DOUBLE_TAP_MS) annulent l'avance en
        // attente et reculent d'un cran a la place - reaction immediate
        // pour le retour en arriere, seule l'avance a besoin d'attendre.
        var pendingAdvanceTimer = null;
        var lastTapAt = 0;

        document.addEventListener('click', function(event) {
            if (event.target.closest && event.target.closest(GESTURE_EXCLUDE)) return;
            if (Date.now() < suppressClickUntil) return;
            if (!playing) return;

            var now = Date.now();
            if (pendingAdvanceTimer && (now - lastTapAt) < DOUBLE_TAP_MS) {
                clearTimeout(pendingAdvanceTimer);
                pendingAdvanceTimer = null;
                lastTapAt = 0;
                speedIndex = (speedIndex - 1 + SPEEDS_PX_S.length) % SPEEDS_PX_S.length;
                localStorage.setItem(SPEED_INDEX_KEY, String(speedIndex));
                return;
            }
            lastTapAt = now;
            pendingAdvanceTimer = setTimeout(function() {
                pendingAdvanceTimer = null;
                speedIndex = (speedIndex + 1) % SPEEDS_PX_S.length;
                localStorage.setItem(SPEED_INDEX_KEY, String(speedIndex));
            }, DOUBLE_TAP_MS);
        });

        // Le mode Traduction plein ecran (verse-num-tap, exclu ci-dessus)
        // reste utilisable independamment - juste mis en pause le temps
        // qu'il soit ouvert pour ne pas defiler invisiblement derriere.
        window.stopAutoScrollReading = pause;
    })();

    var themeRow = document.querySelector('.theme-menu-row');
    if (themeRow) {
        var currentTheme = function() {
            var stored = localStorage.getItem('bukaAMoromona:theme');
            if (stored === 'light' || stored === 'dark') return stored;
            return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
        };
        var syncTheme = function() {
            themeRow.setAttribute('aria-checked', currentTheme() === 'dark' ? 'true' : 'false');
        };
        syncTheme();
        themeRow.addEventListener('click', function() {
            var next = currentTheme() === 'dark' ? 'light' : 'dark';
            localStorage.setItem('bukaAMoromona:theme', next);
            document.documentElement.setAttribute('data-theme', next);
            // Force un reflow synchrone : certains tres vieux WebKit iOS
            // (Safari et Chrome iOS, meme moteur) ne repeignent pas tout
            // le document apres un changement de variable CSS sur <html>,
            // seul l'element interagi (qui a recu le clic) se redessine.
            void document.documentElement.offsetHeight;
            syncTheme();
        });
    }

    // Interrupteur "Defilement automatique" - present UNIQUEMENT dans le
    // menu de la page Bibliotheque (index.html, cf. toc_reset_controls
    // cote Python), jamais sur les pages de lecture elles-memes. Reglage
    // global : bascule juste le localStorage, la logique de defilement
    // gestuel (setupAutoScrollReading) le relit a chaque page de lecture.
    var autoScrollRow = document.querySelector('.auto-scroll-menu-row');
    if (autoScrollRow) {
        var syncAutoScrollRow = function() {
            autoScrollRow.setAttribute('aria-checked', localStorage.getItem('bukaAMoromona:autoScrollMode') === '1' ? 'true' : 'false');
        };
        syncAutoScrollRow();
        autoScrollRow.addEventListener('click', function() {
            if (localStorage.getItem('bukaAMoromona:autoScrollMode') === '1') {
                localStorage.removeItem('bukaAMoromona:autoScrollMode');
            } else {
                localStorage.setItem('bukaAMoromona:autoScrollMode', '1');
            }
            syncAutoScrollRow();
        });
    }

    var textSizeRow = document.querySelector('.text-size-row');
    if (textSizeRow) {
        var sizes = ['xsmall', 'small', 'normal', 'large', 'xlarge', 'xxlarge', 'xxxlarge'];
        var steps = [].slice.call(textSizeRow.querySelectorAll('.text-size-step'));
        var shrinkBtn = steps[0];
        var growBtn = steps[1];

        var currentIndex = function() {
            var attr = document.documentElement.getAttribute('data-text-size');
            var i = sizes.indexOf(attr);
            return i === -1 ? sizes.indexOf('normal') : i;
        };
        var updateButtons = function() {
            var i = currentIndex();
            shrinkBtn.disabled = i === 0;
            growBtn.disabled = i === sizes.length - 1;
        };
        var applySize = function(size) {
            if (size === 'normal') {
                localStorage.removeItem('bukaAMoromona:textSize');
                document.documentElement.removeAttribute('data-text-size');
            } else {
                localStorage.setItem('bukaAMoromona:textSize', size);
                document.documentElement.setAttribute('data-text-size', size);
            }
            updateButtons();
        };

        updateButtons();
        steps.forEach(function(step) {
            step.addEventListener('click', function() {
                var dir = parseInt(step.getAttribute('data-dir'), 10);
                var next = currentIndex() + dir;
                if (next >= 0 && next < sizes.length) applySize(sizes[next]);
            });
        });
    }

    // Popover "..." de l'accueil uniquement (reset_time_row cote Python) -
    // un bouton par volume porteur du badge %/temps (francais, qui inclut deja
    // le temps des guides via le meme bucket ; tahitien). Efface seulement
    // le temps de lecture (bukaAMoromona:readingTime) de CE bucket, jamais
    // la position/% (bukaAMoromona:reading) ni l'autre volume - confirmation
    // requise, action irreversible. Recharge la page pour faire disparaitre
    // les badges de temps deja affiches.
    var RESET_VOLUME_LABELS = { french: 'Livre de Mormon (et ses guides)', tahitian: 'Te Buka a Moromona' };
    [].slice.call(document.querySelectorAll('.reset-time-row')).forEach(function(row) {
        var vol = row.getAttribute('data-reset-volume');
        row.addEventListener('click', function() {
            var label = RESET_VOLUME_LABELS[vol] || vol;
            var ok = window.confirm('Réinitialiser le temps de lecture cumulé pour ' + label + ' ? Ta position de lecture et ton % de progression ne seront pas touchés.');
            if (!ok) return;
            var timesAll = {};
            try { timesAll = JSON.parse(localStorage.getItem('bukaAMoromona:readingTime')) || {}; } catch (e) {}
            delete timesAll[vol];
            localStorage.setItem('bukaAMoromona:readingTime', JSON.stringify(timesAll));
            location.reload();
        });
    });

    function wireToggle(button, content) {
        button.addEventListener('click', function() {
            var isOpen = content.classList.toggle('show');
            button.setAttribute('aria-expanded', String(isOpen));
            // Force un reflow synchrone sur le contenu revele : meme bug de
            // repeinture que le theme (vieux WebKit iOS) - sans ca, le
            // display:block reste applique en interne sans jamais
            // apparaitre visuellement tant qu'aucun autre declencheur
            // (scroll, rotation...) ne force un repaint.
            void content.offsetHeight;
        });
    }

    document.querySelectorAll('.volume-toggle, .accordion-button').forEach(function(button) {
        wireToggle(button, button.nextElementSibling);
    });

    // Arrivee via un signet (#vN) sur une page de guide : isole la ou les
    // entrees du meme verset (un verset peut avoir plusieurs entrees de
    // commentaire : vN, vN-2, vN-3...). Une seule entree est visible a la
    // fois, avec Precedent/Suivant pour naviguer entre elles, et
    // Copier/Partager sur l'entree affichee. Un lien "Retour au verset"
    // est ajoute dans la nav du bas pour revenir au verset francais.
    // Efface directement (synchrone, au clic) la position "Continuer" de CE
    // guide - utilise par "Retour au verset"/Precedent/Suivant plus bas.
    // Deliberement PAS un simple flag lu plus tard par le pagehide de fin de
    // page (moins fiable sur mobile/Safari iOS ou pagehide peut ne pas
    // s'executer a temps sur une navigation vers une nouvelle URL) -
    // l'effacement doit etre termine AVANT que la navigation ne commence.
    // skipGuidePositionSave sert seulement a empecher le pagehide (plus loin
    // dans ce script) de RE-creer l'entree juste apres qu'on vient de
    // l'effacer ici.
    var skipGuidePositionSave = false;
    function clearContinueForThisGuide() {
        skipGuidePositionSave = true;
        var key = guideContent && guideContent.getAttribute('data-volume-key');
        if (!key) return;
        var all = {};
        try { all = JSON.parse(localStorage.getItem('bukaAMoromona:reading')) || {}; } catch (e) {}
        delete all[key];
        localStorage.setItem('bukaAMoromona:reading', JSON.stringify(all));
    }
    // Marque un lien comme "sortie de guide" - le clic est capture par
    // delegation depuis <nav> lui-meme (voir plus bas), un element STABLE
    // jamais recree, plutot qu'un ecouteur attache individuellement a
    // chaque lien.
    function markGuideExitLink(link) {
        link.setAttribute('data-guide-exit', '1');
    }
    var guideContent = document.querySelector('.guide-content');
    if (guideContent && location.hash) {
        var targetId = location.hash.slice(1);
        var baseId = targetId.split('-')[0];
        var matches = [].slice.call(guideContent.querySelectorAll('.guide-entry')).filter(function(el) {
            return el.id === baseId || el.id.indexOf(baseId + '-') === 0;
        });
        if (matches.length) {
            guideContent.classList.add('isolated');
            var current = 0;
            var partIndex = 0;
            var counterEl = null;
            var prevBtn = null;
            var nextBtn = null;

            function showEntry(i) {
                matches.forEach(function(el) { el.classList.remove('target'); });
                matches[i].classList.add('target');
                current = i;
                partIndex = 0;
                if (counterEl) counterEl.textContent = (i + 1) + ' / ' + matches.length;
                if (prevBtn) prevBtn.disabled = i === 0;
                if (nextBtn) nextBtn.disabled = i === matches.length - 1;
            }

            function goToEntry(i) {
                showEntry(i);
                guideContent.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }

            function entryParts(entry) {
                var h4 = entry.querySelector('h4');
                var title = h4 ? h4.textContent.trim() : '';
                var bodyParts = [];
                [].slice.call(entry.children).forEach(function(child) {
                    if (child === h4) return;
                    var head = child.querySelector('.commentary-head');
                    var t;
                    if (head) {
                        // Start to Finish : question et reponse sont dans le
                        // meme <p>, sans separation - on isole la question
                        // (span.commentary-head) du reste pour les afficher
                        // sur des lignes distinctes au Copier/Partager.
                        var clone = child.cloneNode(true);
                        var cloneHead = clone.querySelector('.commentary-head');
                        var question = cloneHead.textContent.trim();
                        cloneHead.parentNode.removeChild(cloneHead);
                        var answer = clone.textContent.trim();
                        t = answer ? question + '\\n\\n' + answer : question;
                    } else {
                        t = child.textContent.trim();
                    }
                    if (t) bodyParts.push(t);
                });
                return {
                    verseRef: entry.getAttribute('data-verse-ref'),
                    verseText: entry.getAttribute('data-verse-text'),
                    title: title,
                    bodyParts: bodyParts
                };
            }

            function todayLong() {
                var d = new Date();
                var text = d.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
                return text.charAt(0).toUpperCase() + text.slice(1);
            }

            function underline(str) {
                return str.split('').map(function(c) { return c + '\\u0332'; }).join('');
            }

            // Retire les references entre parentheses du corps du texte
            // ("(voir 1 Nephi 2:16)", "(Ensign, oct. 2011, p. 43)"...) -
            // option de partage uniquement (jamais Copier), non recursif
            // mais suffisant : les parentheses de ce contenu ne s'embrouillent
            // jamais entre elles (verifie sur le Student Manual).
            function stripParenRefs(text) {
                return text.replace(/\\s*\\([^()]*\\)/g, '').replace(/[ \\t]{2,}/g, ' ').trim();
            }

            // Un message Messenger au-dela d'un certain nombre de caracteres
            // est coupe automatiquement par Messenger. Non documentee
            // officiellement, mais mesuree empiriquement par l'utilisateur :
            // un message de 5000 caracteres exactement est coupe en plein mot
            // pile a cette limite (teste en conditions reelles, 2026-08-14) -
            // marge de securite retenue pour le prefixe "(x/y)" ajoute a
            // chaque morceau. Le texte est decoupe en plusieurs messages a
            // envoyer a la suite plutot que risquer une troncature silencieuse.
            var MESSENGER_CHUNK_MAX = 4900;

            function splitLongBlock(text, maxLen) {
                // Secours si un seul paragraphe depasse a lui seul la limite :
                // coupe au dernier espace avant la limite, jamais en plein mot.
                var parts = [];
                while (text.length > maxLen) {
                    var cut = text.lastIndexOf(' ', maxLen);
                    if (cut <= 0) cut = maxLen;
                    parts.push(text.slice(0, cut));
                    text = text.slice(cut).trim();
                }
                parts.push(text);
                return parts;
            }

            function entryBlocks(entry, underlineNotesLabel, stripRefs) {
                var p = entryParts(entry);
                var notesLabel = underlineNotesLabel ? underline('Notes du guide') : 'Notes du guide';
                var bodyParts = stripRefs ? p.bodyParts.map(stripParenRefs) : p.bodyParts;

                var blocks = [todayLong()];
                if (p.verseRef && p.verseText) {
                    blocks.push(p.verseRef);
                    blocks.push(p.verseText);
                    blocks.push(notesLabel);
                }
                // Titre (<h4> : Gospel Doctrine, Student Manual, ScripturePlus,
                // BOM Evidence) - perdu par inadvertance lors du refactor vers
                // entryBlocks() (8ffcfdec), jamais reintegre depuis. guide2/
                // guide3/guide8 n'ont pas de <h4> donc p.title est vide, ignore.
                if (p.title) blocks.push(p.title);
                return blocks.concat(bodyParts);
            }

            // Copier : texte integral, jamais decoupe (destination inconnue
            // - Notes, email... pas forcement Messenger), jamais de retrait
            // de reference non plus (ce toggle n'existe que sur Partager).
            function entryFullText(entry, underlineNotesLabel) {
                return entryBlocks(entry, underlineNotesLabel, false).join('\\n\\n');
            }

            // Partager : decoupe en plusieurs messages, uniquement pour ne
            // jamais depasser la limite Messenger (voir MESSENGER_CHUNK_MAX).
            function entryTextParts(entry, underlineNotesLabel, stripRefs) {
                var blocks = entryBlocks(entry, underlineNotesLabel, stripRefs);

                var safeBlocks = [];
                blocks.forEach(function(b) {
                    if (b.length > MESSENGER_CHUNK_MAX) {
                        safeBlocks = safeBlocks.concat(splitLongBlock(b, MESSENGER_CHUNK_MAX));
                    } else {
                        safeBlocks.push(b);
                    }
                });

                var chunks = [];
                var chunkCur = '';
                safeBlocks.forEach(function(b) {
                    var candidate = chunkCur ? chunkCur + '\\n\\n' + b : b;
                    if (candidate.length > MESSENGER_CHUNK_MAX && chunkCur) {
                        chunks.push(chunkCur);
                        chunkCur = b;
                    } else {
                        chunkCur = candidate;
                    }
                });
                if (chunkCur) chunks.push(chunkCur);

                if (chunks.length > 1) {
                    chunks = chunks.map(function(c, i) {
                        return '(' + (i + 1) + '/' + chunks.length + ')\\n' + c;
                    });
                }
                return chunks;
            }

            function showToast(message) {
                var toast = document.createElement('div');
                toast.className = 'toast';
                toast.textContent = message;
                document.body.appendChild(toast);
                requestAnimationFrame(function() { toast.classList.add('show'); });
                setTimeout(function() {
                    toast.classList.remove('show');
                    setTimeout(function() { toast.remove(); }, 300);
                }, 2000);
            }

            var controls = document.createElement('div');
            controls.className = 'entry-card-controls';

            if (matches.length > 1) {
                var navRow = document.createElement('div');
                navRow.className = 'entry-card-nav';

                prevBtn = document.createElement('button');
                prevBtn.type = 'button';
                prevBtn.textContent = '‹';
                prevBtn.setAttribute('aria-label', 'Entree precedente');
                prevBtn.addEventListener('click', function() {
                    if (current > 0) goToEntry(current - 1);
                });

                counterEl = document.createElement('span');
                counterEl.className = 'entry-card-counter';

                nextBtn = document.createElement('button');
                nextBtn.type = 'button';
                nextBtn.textContent = '›';
                nextBtn.setAttribute('aria-label', 'Entree suivante');
                nextBtn.addEventListener('click', function() {
                    if (current < matches.length - 1) goToEntry(current + 1);
                });

                navRow.appendChild(prevBtn);
                navRow.appendChild(counterEl);
                navRow.appendChild(nextBtn);
                controls.appendChild(navRow);
            }

            var actionsRow = document.createElement('div');
            actionsRow.className = 'entry-card-actions';

            var ICON_COPY = '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"></rect><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"></path></svg>';
            var ICON_CHECK = '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"></path></svg>';
            var ICON_SHARE = '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3"></circle><circle cx="6" cy="12" r="3"></circle><circle cx="18" cy="19" r="3"></circle><line x1="8.59" x2="15.42" y1="13.51" y2="17.49"></line><line x1="15.41" x2="8.59" y1="6.51" y2="10.49"></line></svg>';

            var copyBtn = document.createElement('button');
            copyBtn.type = 'button';
            copyBtn.innerHTML = ICON_COPY;
            copyBtn.setAttribute('aria-label', 'Copier');
            copyBtn.title = 'Copier';
            copyBtn.addEventListener('click', function() {
                navigator.clipboard.writeText(entryFullText(matches[current], true)).then(function() {
                    showToast('Copie dans le presse-papier');
                    copyBtn.innerHTML = ICON_CHECK;
                    copyBtn.classList.add('copied');
                    setTimeout(function() {
                        copyBtn.innerHTML = ICON_COPY;
                        copyBtn.classList.remove('copied');
                    }, 2000);
                }, function() {
                    showToast('Impossible de copier');
                });
            });

            var shareBtn = document.createElement('button');
            shareBtn.type = 'button';
            shareBtn.innerHTML = ICON_SHARE;
            shareBtn.setAttribute('aria-label', 'Partager');
            shareBtn.title = 'Partager';
            shareBtn.addEventListener('click', function() {
                var parts = entryTextParts(matches[current], false, refsHidden());
                var i = partIndex % parts.length;
                var text = parts[i];
                if (parts.length > 1) {
                    showToast('Partie ' + (i + 1) + '/' + parts.length + ' - partage-la, puis reclique pour la suite');
                }
                partIndex = (i + 1) % parts.length;
                var shareData = { text: text };
                if (navigator.share) {
                    navigator.share(shareData).catch(function() {});
                } else {
                    navigator.clipboard.writeText(text).then(function() {
                        showToast('Copie dans le presse-papier');
                    }, function() {
                        showToast('Impossible de copier');
                    });
                }
            });

            // Interrupteur persistant : retire les references entre
            // parentheses du corps du texte au moment de Partager
            // uniquement (jamais Copier). Etat garde en localStorage,
            // comme les autres reglages du site (taille de texte, signets).
            var REFS_HIDE_KEY = 'bukaAMoromona:hideRefsOnShare';
            function refsHidden() { return localStorage.getItem(REFS_HIDE_KEY) === '1'; }

            var refsToggleBtn = document.createElement('button');
            refsToggleBtn.type = 'button';
            refsToggleBtn.className = 'refs-toggle-btn';
            refsToggleBtn.textContent = '(…)';
            function updateRefsToggleUI() {
                var hidden = refsHidden();
                refsToggleBtn.setAttribute('aria-pressed', hidden ? 'true' : 'false');
                refsToggleBtn.classList.toggle('active', hidden);
                refsToggleBtn.title = hidden
                    ? 'Références (...) masquées au partage - cliquer pour les remettre'
                    : 'Masquer les références (...) au partage';
            }
            refsToggleBtn.addEventListener('click', function() {
                if (refsHidden()) localStorage.removeItem(REFS_HIDE_KEY);
                else localStorage.setItem(REFS_HIDE_KEY, '1');
                updateRefsToggleUI();
            });
            updateRefsToggleUI();

            actionsRow.appendChild(copyBtn);
            actionsRow.appendChild(shareBtn);
            actionsRow.appendChild(refsToggleBtn);
            controls.appendChild(actionsRow);

            guideContent.parentNode.insertBefore(controls, guideContent.nextSibling);
            // Arrivee via "Continuer" avec une sous-entree precise dans le
            // hash (ex. #v1-5, 5e entree du verset 1) : afficher directement
            // celle-ci plutot que de toujours retomber sur la 1ere (bug
            // corrige - showEntry(0) etait appele sans condition avant).
            var initialIndex = 0;
            for (var mi = 0; mi < matches.length; mi++) {
                if (matches[mi].id === targetId) { initialIndex = mi; break; }
            }
            showEntry(initialIndex);
            // Le navigateur scrolle nativement vers l'ancre (#v3) AVANT/
            // pendant que ce script isole l'entree (les autres passent en
            // display:none) - resultat : l'ouverture atterrit en plein
            // milieu du texte, h1/h2 (titre du guide + chapitre) restes
            // au-dessus, hors ecran. Corrige uniquement pour une entree
            // JAMAIS OUVERTE (par page+ancre precise, pas par guide entier -
            // un guide deja visite via une AUTRE entree doit quand meme
            // ouvrir en haut ses propres entrees encore inedites) ; une
            // entree deja ouverte au moins une fois (Continuer y compris)
            // garde le comportement actuel inchange, sur demande explicite.
            var VISITED_GUIDE_ENTRIES_KEY = 'bukaAMoromona:visitedGuideEntries';
            var visitedEntryKey = location.pathname + '#' + targetId;
            var visitedGuideEntries = {};
            try { visitedGuideEntries = JSON.parse(localStorage.getItem(VISITED_GUIDE_ENTRIES_KEY)) || {}; } catch (e) {}
            if (!visitedGuideEntries[visitedEntryKey]) {
                // Une seule tentative (rAF, ou meme rAF+"load") ne suffit
                // pas de façon fiable : le navigateur peut rejouer son
                // propre scroll natif vers l'ancre a plusieurs reprises
                // pendant que la mise en page se stabilise (images qui se
                // chargent...), y compris APRES l'evenement "load" - mesure
                // empiriquement sur ce site (BOM Evidence notamment).
                // Reforce donc a plusieurs echeances etalees sur 1.5s -
                // seule methode fiable trouvee pour gagner cette course
                // contre un re-scroll natif dont le timing exact varie.
                var forceScrollTop = function() { window.scrollTo(0, 0); };
                requestAnimationFrame(forceScrollTop);
                window.addEventListener('load', forceScrollTop);
                [50, 150, 300, 600, 1000, 1500].forEach(function(delay) {
                    setTimeout(forceScrollTop, delay);
                });
                visitedGuideEntries[visitedEntryKey] = 1;
                try { localStorage.setItem(VISITED_GUIDE_ENTRIES_KEY, JSON.stringify(visitedGuideEntries)); } catch (e) {}
            }
            // Le navigateur scrolle nativement vers l'ancre (#v3) AVANT/
            // pendant que ce script isole l'entree (les autres passent en
            // display:none) - resultat : l'ouverture atterrit en plein
            // milieu du texte, h1/h2 (titre du guide + chapitre) restes
            // au-dessus, hors ecran. Corrige UNIQUEMENT pour un guide
            // jamais visite (aucune entree encore sauvegardee dans
            // bukaAMoromona:reading pour ce volume) - un guide deja visite
            // (arrivee via "Continuer" ou tout autre signet du meme guide)
            // garde le comportement actuel inchange, sur demande explicite.
            var volKeyForScroll = guideContent.getAttribute('data-volume-key');
            var guideAlreadyVisited = false;
            if (volKeyForScroll) {
                try {
                    var savedReadingForScroll = JSON.parse(localStorage.getItem('bukaAMoromona:reading')) || {};
                    guideAlreadyVisited = !!savedReadingForScroll[volKeyForScroll];
                } catch (e) {}
            }
            if (!guideAlreadyVisited) {
                // rAF pour executer apres que le navigateur ait fini son
                // propre scroll natif vers l'ancre, sinon il peut regagner.
                requestAnimationFrame(function() { window.scrollTo(0, 0); });
            }

            var bookIdx = guideContent.getAttribute('data-book-idx');
            var chapterIdx = guideContent.getAttribute('data-chapter-idx');
            var nav = document.querySelector('nav');
            if (bookIdx && chapterIdx && nav) {
                var backLink = document.createElement('a');
                backLink.href = '../../chapters-fr/chapter_' + bookIdx + '_' + chapterIdx + '.html#' + baseId;
                backLink.textContent = 'Retour au verset';
                // "Retour au verset"/Precedent/Suivant = l'utilisateur quitte
                // deliberement cette entree de guide (pas juste ferme
                // l'onglet ou navigue ailleurs par accident) - le "Continuer"
                // de ce signet ne doit plus reapparaitre a l'accueil.
                markGuideExitLink(backLink);
                nav.insertBefore(backLink, nav.firstChild);

                // "Accueil" (lien statique du template CHAPTER_NAV) - sur
                // demande explicite, NE compte PAS comme une sortie
                // volontaire de cette entree (contrairement a Retour au
                // verset/Precedent/Suivant juste en dessous) : navigation
                // normale, non interceptee par la delegation nav ci-dessous,
                // donc le pagehide sauvegarde la position comme le ferait
                // un retour par geste natif du telephone.

                // Arrive via signet = simple consultation ponctuelle d'un
                // verset, pas un parcours du guide lui-meme : Precedent/
                // Suivant doit continuer la LECTURE du Livre de Mormon
                // francais (chapitre reel +-1), jamais rester dans le guide
                // en mode "liste complete" du chapitre voisin. Mute l'element
                // EXISTANT (plus de replaceChild) - la delegation depuis nav
                // ne depend plus de l'identite exacte de l'element clique.
                [].slice.call(nav.querySelectorAll('a')).forEach(function(a) {
                    var m = a.getAttribute('href').match(/^chapter_(\d+)_(\d+)\.html$/);
                    if (!m) return;
                    a.href = '../../chapters-fr/chapter_' + m[1] + '_' + m[2] + '.html';
                    markGuideExitLink(a);
                });

                // Delegation : un seul ecouteur sur <nav> (jamais recree),
                // plutot qu'un ecouteur par lien individuel - cf. le
                // commentaire de markGuideExitLink plus haut.
                nav.addEventListener('click', function(event) {
                    var link = event.target.closest && event.target.closest('a[data-guide-exit]');
                    if (!link) return;
                    event.preventDefault();
                    var href = link.href;
                    clearContinueForThisGuide();
                    setTimeout(function() { window.location.href = href; }, 50);
                });
            }
        }
    }

    // Glossaire au tap (tahitien pour le volume "Livre de Mormon (tahitien)",
    // anglais pour "General Conference") : chaque mot ayant une entree dans
    // le glossaire est tague <span class="tah-word"|"en-word"> au moment de
    // la generation - au tap, on charge le glossaire une seule fois (fetch +
    // cache memoire) et on affiche la glose dans une bulle sous le mot.
    // Meme mecanique pour les deux glossaires, juste selecteur/URL differents.
    function setupTapToTranslate(selector, dictUrl, audioUrl, defUrl) {
        if (!document.querySelector(selector)) return;
        var dictPromise = null;
        var audioDictPromise = null;
        var defDictPromise = null;
        var popup = null;
        var activeWord = null;

        function loadDict() {
            if (!dictPromise) {
                dictPromise = fetch(dictUrl).then(function(r) { return r.json(); }).catch(function() { return {}; });
            }
            return dictPromise;
        }

        function loadAudioDict() {
            if (!audioUrl) return Promise.resolve({});
            if (!audioDictPromise) {
                audioDictPromise = fetch(audioUrl).then(function(r) { return r.json(); }).catch(function() { return {}; });
            }
            return audioDictPromise;
        }

        function loadDefDict() {
            if (!defUrl) return Promise.resolve({});
            if (!defDictPromise) {
                defDictPromise = fetch(defUrl).then(function(r) { return r.json(); }).catch(function() { return {}; });
            }
            return defDictPromise;
        }

        function closePopup() {
            if (popup) { popup.remove(); popup = null; }
            if (activeWord) { activeWord.classList.remove('active'); activeWord = null; }
        }

        // Reconstruit le style categorie grammaticale (bleu, italique) a partir
        // du texte brut, sans donnee structuree separee - 2 formats connus car
        // generes par nos propres scripts de scraping : "vt: battre, ..." (reo.pf,
        // categorie+deux-points) et "n.c. recit, ..." / "v.t." seul (Fare Vana'a,
        // categorie en abreviations a points, jamais suivie de deux-points).
        var CAT_COLON_RE = /^([a-zàâäéèêëïîôöùûüç]{1,6}):\s*/i;
        var CAT_DOT_RE = /^((?:[a-zàâäéèêëïîôöùûüç]{1,4}\.){1,3})\s*/i;

        function appendStyledLine(container, line) {
            if (!line) return;
            var lineEl = document.createElement('div');
            var m = line.match(CAT_COLON_RE) || line.match(CAT_DOT_RE);
            if (m) {
                var catSpan = document.createElement('span');
                catSpan.className = 'tah-popup-cat';
                catSpan.textContent = m[0];
                lineEl.appendChild(catSpan);
                lineEl.appendChild(document.createTextNode(line.slice(m[0].length)));
            } else {
                lineEl.textContent = line;
            }
            container.appendChild(lineEl);
        }

        function renderLines(container, text) {
            container.textContent = '';
            text.split('\\n').forEach(function(line) { appendStyledLine(container, line); });
        }

        // Prononciation reelle des lettres empruntees (absentes du tahitien natif,
        // f/h/m/n/p/r/t/v/') dans les noms/mots bibliques transcrits avec leur
        // orthographe d'origine (ex. Alama, Babulonia) - regle systematique
        // confirmee par l'utilisateur, sans liste d'exceptions : b->p, d->t,
        // l->r, s->t, z->t ; k et les voyelles (dont u, jamais "ou") inchanges.
        var PHONETIC_MAP = { b: 'p', d: 't', l: 'r', s: 't', z: 't', B: 'P', D: 'T', L: 'R', S: 'T', Z: 'T' };
        function toPhoneticTahitian(text) {
            return text.replace(/[bdlszBDLSZ]/g, function(ch) { return PHONETIC_MAP[ch]; });
        }

        var AUDIO_ICON = '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3c0-1.77-1.02-3.29-2.5-4.03v8.05c1.48-.73 2.5-2.25 2.5-4.02zM14 3.23v2.06c2.89.86 5 3.54 5 6.71s-2.11 5.85-5 6.71v2.06c4.01-.91 7-4.49 7-8.77s-2.99-7.86-7-8.77z"/></svg>';
        var INFO_ICON = '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z"/></svg>';

        function showPopup(el, gloss, audioSrc, def) {
            closePopup();
            activeWord = el;
            el.classList.add('active');
            popup = document.createElement('div');
            popup.className = 'tah-popup';

            var header = document.createElement('div');
            header.className = 'tah-popup-header';
            var titleEl = document.createElement('div');
            titleEl.className = 'tah-popup-title';
            titleEl.textContent = el.textContent;
            header.appendChild(titleEl);

            var phoneticText = toPhoneticTahitian(el.textContent);
            if (phoneticText !== el.textContent) {
                var phoneticEl = document.createElement('div');
                phoneticEl.className = 'tah-popup-phonetic';
                phoneticEl.textContent = phoneticText;
                header.appendChild(phoneticEl);
            }

            var icons = document.createElement('div');
            icons.className = 'tah-popup-icons';
            if (audioSrc) {
                var audioBtn = document.createElement('button');
                audioBtn.className = 'tah-popup-audio-btn';
                audioBtn.type = 'button';
                audioBtn.setAttribute('aria-label', 'Écouter la prononciation');
                audioBtn.innerHTML = AUDIO_ICON;
                audioBtn.addEventListener('click', function(event) {
                    event.stopPropagation();
                    new Audio(audioSrc).play().catch(function() {});
                });
                icons.appendChild(audioBtn);
            }

            // Sens precis pour ce verset (pose a la generation en comparant
            // au texte francais officiel du meme verset, cf. disambiguate_sense
            // dans generate_pages.py) : si present, il devient le texte
            // principal et la liste complete reo.pf rejoint la definition
            // Fare Vana'a derriere le (i) - sinon comportement inchange
            // (liste complete en principal, rien de plus a montrer que
            // Fare Vana'a derriere le (i)).
            var matchedSense = el.getAttribute('data-sense');
            var primaryText = matchedSense || gloss;

            var defEl = null;
            if (matchedSense || (def && def.text)) {
                defEl = document.createElement('div');
                defEl.className = 'tah-popup-definition';
                defEl.style.display = 'none';

                if (matchedSense) {
                    var fullGlossText = document.createElement('div');
                    fullGlossText.className = 'tah-popup-definition-text';
                    renderLines(fullGlossText, gloss);
                    defEl.appendChild(fullGlossText);
                }
                if (def && def.text) {
                    var defText = document.createElement('div');
                    defText.className = 'tah-popup-definition-text';
                    renderLines(defText, def.text);
                    defEl.appendChild(defText);
                    var sourceEl = document.createElement('span');
                    sourceEl.className = 'tah-popup-definition-source';
                    sourceEl.textContent = "Source : Fare Vana'a";
                    defEl.appendChild(sourceEl);
                }

                var infoBtn = document.createElement('button');
                infoBtn.className = 'tah-popup-info-btn';
                infoBtn.type = 'button';
                infoBtn.setAttribute('aria-label', 'Voir la définition complète');
                infoBtn.innerHTML = INFO_ICON;
                infoBtn.addEventListener('click', function(event) {
                    event.stopPropagation();
                    defEl.style.display = defEl.style.display === 'none' ? 'block' : 'none';
                });
                icons.appendChild(infoBtn);
            }
            header.appendChild(icons);
            popup.appendChild(header);

            var textEl = document.createElement('div');
            textEl.className = 'tah-popup-text';
            renderLines(textEl, primaryText);
            popup.appendChild(textEl);

            if (defEl) popup.appendChild(defEl);

            var arrow = document.createElement('div');
            arrow.className = 'tah-popup-arrow';
            popup.appendChild(arrow);

            popup.style.maxWidth = Math.min(320, window.innerWidth - 24) + 'px';
            popup.addEventListener('click', function(event) {
                event.stopPropagation();
                closePopup();
            });
            document.body.appendChild(popup);
            positionPopup(el, popup, arrow);
        }

        // Recalcule position de la bulle + pointe par rapport au mot - appele a
        // l'ouverture et a chaque scroll (la bulle reste ouverte et suit le mot
        // au lieu de se fermer, sur demande explicite de l'utilisateur).
        function positionPopup(el, popupEl, arrowEl) {
            var wordRect = el.getBoundingClientRect();
            var popupRect = popupEl.getBoundingClientRect();
            var left = Math.min(Math.max(8, wordRect.left), window.innerWidth - popupRect.width - 8);
            var top = wordRect.bottom + 10;
            var openedBelow = true;
            if (top + popupRect.height > window.innerHeight - 8) {
                top = wordRect.top - popupRect.height - 10;
                openedBelow = false;
            }
            popupEl.style.left = left + 'px';
            popupEl.style.top = top + 'px';

            var wordCenterX = wordRect.left + wordRect.width / 2;
            var arrowX = wordCenterX - left - 6;
            arrowX = Math.max(14, Math.min(arrowX, popupRect.width - 26));
            arrowEl.style.left = arrowX + 'px';
            if (openedBelow) {
                arrowEl.style.top = '-6px';
                arrowEl.style.bottom = '';
            } else {
                arrowEl.style.bottom = '-6px';
                arrowEl.style.top = '';
            }
        }

        // Delegation depuis document (pas d'attache par mot) : les mots du
        // mode Traduction plein ecran sont des clones ajoutes apres coup
        // (cf. openTranslation) et n'auraient jamais recu de listener direct
        // - deja documente comme peu fiable sur Android Chrome de toute
        // facon (cf. feedback_mobile_click_delegation).
        document.addEventListener('click', function(event) {
            // Dates des resumes de chapitre 1 (.tah-date, cf. wrap_tah_dates
            // dans generate_pages.py) : ecriture tahitienne deja embarquee en
            // data-words a la generation, meme bulle visuelle (showPopup)
            // que le tap-to-translate mais sans dictionnaire/audio/definition.
            var dateEl = event.target.closest('.tah-date');
            if (dateEl) {
                event.stopPropagation();
                if (activeWord === dateEl) { closePopup(); return; }
                showPopup(dateEl, dateEl.getAttribute('data-words'), null, null);
                return;
            }
            var el = event.target.closest(selector);
            if (!el) return;
            event.stopPropagation();
            if (activeWord === el) { closePopup(); return; }
            Promise.all([loadDict(), loadAudioDict(), loadDefDict()]).then(function(results) {
                var gloss = results[0][el.getAttribute('data-w')];
                var audioSrc = results[1][el.getAttribute('data-w')];
                var def = results[2][el.getAttribute('data-w')];
                if (gloss) showPopup(el, gloss, audioSrc, def);
            });
        });
        window.addEventListener('scroll', function() {
            if (popup && activeWord) {
                positionPopup(activeWord, popup, popup.querySelector('.tah-popup-arrow'));
            }
        }, true);
        window.__closeTahPopup = closePopup;
    }

    // Tap-to-translate desactive pendant le mode "Defilement automatique"
    // (reglage global, cf. setupAutoScrollReading plus haut) - tout tap sur
    // un mot/date sert alors a piloter le defilement (demarrer/vitesse) au
    // lieu d'ouvrir la bulle de traduction, comme demande explicitement.
    if (localStorage.getItem('bukaAMoromona:autoScrollMode') !== '1') {
        setupTapToTranslate('.tah-word', '../tah_dict.json', '../tah_audio.json', '../tah_definitions.json');
    }

    // Mode "Traduction" plein ecran : tap sur un numero de verset tahitien
    // (.verse-num-tap) -> overlay avec CE SEUL verset dans 2 panneaux
    // (tahitien/francais) qui defilent en synchronisation proportionnelle
    // (memes % de progression - pas la meme longueur de texte dans les 2
    // langues). Traduction francaise deja embarquee en JSON inerte par
    // generate_pages.py (.translation-fr-verses, enfant de .verses-tah),
    // aucun fetch. Absent sur toute page sans ce bloc (francais, guides...)
    // - tout le reste de cette IIFE ne s'execute donc que sur les pages
    // tahitiennes. Resolu PAR TAP (versesContainer/translationFr/
    // translationRef recalcules a chaque ouverture depuis le plus proche
    // .verses-tah du numero de verset tape, pas une seule fois au chargement
    // de la page) + listener delegue sur document (pas un par
    // .verse-num-tap) : le defilement automatique infini (cf.
    // setupAutoScrollReading) injecte d'autres chapitres tahitiens dans le
    // DOM apres coup, chacun avec son propre bloc traduction/reference -
    // sans ca, seul le tout premier chapitre charge resterait utilisable.
    (function() {
        if (!document.querySelector('.verses-tah')) return;

        var overlay = null, tahPane = null, frPane = null, prevBtn = null, nextBtn = null;
        var translationFr = {};
        var verseNums = [];
        var translationRef = '';
        var versesContainer = null;
        var currentVerse = null;
        var syncing = false;

        function buildOverlay() {
            overlay = document.createElement('div');
            overlay.className = 'translation-overlay';

            var header = document.createElement('div');
            header.className = 'translation-header';
            var closeBtn = document.createElement('button');
            closeBtn.type = 'button';
            closeBtn.className = 'translation-close';
            closeBtn.setAttribute('aria-label', 'Fermer');
            closeBtn.textContent = '×';
            closeBtn.addEventListener('click', closeOverlay);
            header.appendChild(closeBtn);

            var titles = document.createElement('div');
            titles.className = 'translation-titles';
            var titleEl = document.createElement('div');
            titleEl.className = 'translation-title';
            titleEl.textContent = 'Traduction';
            titles.appendChild(titleEl);
            var refEl = document.createElement('div');
            refEl.className = 'translation-ref';
            refEl.textContent = translationRef || '';
            titles.appendChild(refEl);
            header.appendChild(titles);
            overlay.appendChild(header);

            var body = document.createElement('div');
            body.className = 'translation-body';

            var tahLabel = document.createElement('div');
            tahLabel.className = 'translation-lang-label';
            tahLabel.textContent = 'tahitien';
            body.appendChild(tahLabel);

            tahPane = document.createElement('div');
            tahPane.className = 'translation-pane';
            tahPane.setAttribute('data-lang', 'tah');
            body.appendChild(tahPane);

            var frLabel = document.createElement('div');
            frLabel.className = 'translation-lang-label';
            frLabel.textContent = 'français';
            body.appendChild(frLabel);

            frPane = document.createElement('div');
            frPane.className = 'translation-pane';
            frPane.setAttribute('data-lang', 'fr');
            body.appendChild(frPane);

            overlay.appendChild(body);

            var footer = document.createElement('div');
            footer.className = 'translation-footer';
            prevBtn = document.createElement('button');
            prevBtn.type = 'button';
            prevBtn.className = 'translation-nav-btn';
            prevBtn.textContent = '‹ Verset précédent';
            prevBtn.addEventListener('click', function() { gotoVerse(-1); });
            footer.appendChild(prevBtn);
            nextBtn = document.createElement('button');
            nextBtn.type = 'button';
            nextBtn.className = 'translation-nav-btn';
            nextBtn.textContent = 'Verset suivant ›';
            nextBtn.addEventListener('click', function() { gotoVerse(1); });
            footer.appendChild(nextBtn);
            overlay.appendChild(footer);

            tahPane.addEventListener('scroll', function() { syncScroll(tahPane, frPane); });
            frPane.addEventListener('scroll', function() { syncScroll(frPane, tahPane); });

            document.body.appendChild(overlay);
        }

        // Defilement libre dans un panneau, l'autre suit a la MEME fraction
        // de progression (scrollTop / (scrollHeight - clientHeight)) plutot
        // qu'en pixels - le tahitien et le francais n'ont jamais la meme
        // longueur pour un meme verset. Drapeau de reentrance releve en rAF
        // (pas immediatement) : le scroll programmatique du panneau cible
        // declenche lui-meme un evenement scroll qu'il ne faut pas re-suivre.
        function syncScroll(src, dst) {
            if (syncing) return;
            syncing = true;
            var srcMax = src.scrollHeight - src.clientHeight;
            var dstMax = dst.scrollHeight - dst.clientHeight;
            if (srcMax > 0 && dstMax > 0) {
                dst.scrollTop = (src.scrollTop / srcMax) * dstMax;
            }
            // setTimeout plutot que requestAnimationFrame : ce dernier peut
            // ne jamais se declencher si la page/onglet est en arriere-plan
            // au moment du scroll (throttling navigateur), ce qui bloquerait
            // definitivement la synchronisation (drapeau syncing jamais
            // releve).
            setTimeout(function() { syncing = false; }, 0);
        }

        function renderVerse(num) {
            currentVerse = num;
            tahPane.textContent = '';
            var sourceP = versesContainer ? versesContainer.querySelector('#v' + num) : null;
            if (sourceP) {
                // Clone du <p> reel (pas une reconstruction du texte) : les
                // <span class="tah-word" data-w… data-sense…> du tap-to-
                // translate sont donc preserves tels quels et restent
                // cliquables via la delegation posee dans setupTapToTranslate.
                var clone = sourceP.cloneNode(true);
                clone.removeAttribute('id');
                tahPane.appendChild(clone);
            }

            frPane.textContent = '';
            var frP = document.createElement('p');
            frP.className = 'verse-fr';
            var sup = document.createElement('sup');
            sup.textContent = num;
            frP.appendChild(sup);
            frP.appendChild(document.createTextNode(translationFr[num] || ''));
            frPane.appendChild(frP);

            tahPane.scrollTop = 0;
            frPane.scrollTop = 0;

            var idx = verseNums.indexOf(Number(num));
            prevBtn.disabled = idx <= 0;
            nextBtn.disabled = idx === -1 || idx >= verseNums.length - 1;
        }

        function gotoVerse(delta) {
            var idx = verseNums.indexOf(Number(currentVerse));
            var nextIdx = idx + delta;
            if (nextIdx < 0 || nextIdx >= verseNums.length) return;
            renderVerse(verseNums[nextIdx]);
        }

        function openTranslation(tapEl) {
            var container = tapEl.closest('.verses-tah');
            if (!container) return;
            var frDataEl = container.querySelector('.translation-fr-verses');
            var fr = {};
            try { fr = frDataEl ? (JSON.parse(frDataEl.textContent) || {}) : {}; } catch (e) {}
            var nums = Object.keys(fr).map(Number).sort(function(a, b) { return a - b; });
            if (!nums.length) return;
            versesContainer = container;
            translationFr = fr;
            verseNums = nums;
            translationRef = container.getAttribute('data-translation-ref') || '';

            if (window.__closeTahPopup) window.__closeTahPopup();
            if (window.stopAutoScrollReading) window.stopAutoScrollReading();
            if (!overlay) buildOverlay();
            var refEl = overlay.querySelector('.translation-ref');
            if (refEl) refEl.textContent = translationRef;
            renderVerse(tapEl.getAttribute('data-verse-tap'));
            overlay.style.display = 'flex';
            document.body.style.overflow = 'hidden';
            if (window.history && window.history.pushState) {
                history.pushState({ translationOverlay: true }, '', location.href);
            }
        }

        function closeOverlay() {
            if (!overlay || overlay.style.display === 'none' || overlay.style.display === '') return false;
            overlay.style.display = 'none';
            document.body.style.overflow = '';
            return true;
        }

        window.closeTranslationOverlay = closeOverlay;

        document.addEventListener('keydown', function(event) {
            if (event.key === 'Escape') closeOverlay();
        });

        document.addEventListener('click', function(event) {
            var el = event.target.closest('.verse-num-tap');
            if (!el) return;
            event.stopPropagation();
            openTranslation(el);
        });
    })();

    // Suivi de la position de lecture, generique pour tout volume : sauve en
    // localStorage le verset/entree actuellement en haut de l'ecran, une
    // position independante par volume (clef = data-volume-key). Un futur
    // volume n'a qu'a poser data-volume-key/data-volume-title sur son
    // conteneur de page pour heriter automatiquement de "Continuer la
    // lecture" - aucun code specifique a ajouter ici.
    var READING_STORAGE_KEY = 'bukaAMoromona:reading';
    var readingTrack = document.querySelector('[data-volume-key]');
    if (readingTrack) {
        var volumeKey = readingTrack.getAttribute('data-volume-key');
        var volumeTitle = readingTrack.getAttribute('data-volume-title');
        // Rappelee par le defilement automatique infini (cf.
        // setupAutoScrollReading) des que le chapitre injecte affiche a
        // l'ecran change - sans ca, readingTrack resterait fige sur le tout
        // premier chapitre charge et "Continuer"/le badge % ne suivraient
        // jamais la vraie position atteinte.
        window.__bukaSetActiveReadingTrack = function(newTrack) {
            readingTrack = newTrack;
            volumeKey = newTrack.getAttribute('data-volume-key');
            volumeTitle = newTrack.getAttribute('data-volume-title');
        };
        var saveTimer = null;
        // Un simple coup d'oeil (page ouverte puis quittee sans defiler) ne
        // doit pas creer d'entree "Continuer" - seul un vrai defilement
        // engage ce volume. Reste false pour l'appel initial (150ms plus
        // bas), passe a true des le premier evenement scroll.
        var hasEngaged = false;

        // Temps de lecture cumule, pour tout volume (francais/tahitien,
        // les 7 guides, Conference generale analogie - generique via
        // data-volume-key, meme principe que saveReadingPosition). Ne
        // compte que le temps ou l'onglet est reellement visible
        // (visibilitychange) - un onglet laisse ouvert en arriere-plan
        // n'incremente rien. Chaque commit ajoute le delta depuis le
        // dernier commit puis remet a zero la fenetre en cours, donc les
        // appels multiples (visibilitychange + pagehide) ne comptent
        // jamais deux fois le meme intervalle.
        var READING_TIME_KEY = 'bukaAMoromona:readingTime';
        {
            // Livre de Mormon francais + les 7 guides partagent UN SEUL
            // compteur ("french") - passer de la lecture au commentaire
            // d'un guide ne coupe pas le temps, ca reste le meme total
            // (sur demande explicite). Tahitien (pas de guide lie) et
            // Conference generale analogie restent des compteurs a part.
            var GUIDE_KEYS_FOR_TIME = Object.keys(__GUIDE_LABELS_JSON__);
            var readingTimeBucket = (volumeKey === 'french' || GUIDE_KEYS_FOR_TIME.indexOf(volumeKey) !== -1) ? 'french' : volumeKey;
            var activeSince = (document.visibilityState === 'visible') ? Date.now() : null;
            var commitReadingTime = function() {
                if (activeSince === null) return;
                var deltaMs = Date.now() - activeSince;
                activeSince = Date.now();
                if (deltaMs <= 0) return;
                var timesAll = {};
                try { timesAll = JSON.parse(localStorage.getItem(READING_TIME_KEY)) || {}; } catch (e) {}
                timesAll[readingTimeBucket] = (timesAll[readingTimeBucket] || 0) + deltaMs;
                localStorage.setItem(READING_TIME_KEY, JSON.stringify(timesAll));
            };
            document.addEventListener('visibilitychange', function() {
                if (document.visibilityState === 'hidden') {
                    commitReadingTime();
                    activeSince = null;
                } else {
                    activeSince = Date.now();
                }
            });
            window.addEventListener('pagehide', commitReadingTime);
        }

        function saveReadingPosition() {
            // L'utilisateur a clique "Retour au verset"/Precedent/Suivant
            // depuis cette page de guide (deja efface synchroniquement au
            // clic, cf. clearContinueForThisGuide plus haut) - ne pas
            // re-creer l'entree ici quand pagehide se declenche en quittant.
            if (skipGuidePositionSave) return;
            var items = readingTrack.querySelectorAll('[id]');
            var current = null;
            for (var i = 0; i < items.length; i++) {
                if (items[i].getBoundingClientRect().bottom > 80) {
                    current = items[i];
                    break;
                }
            }
            // Fraction de defilement a l'interieur de l'element courant (0 =
            // son sommet vient d'entrer dans l'ecran, proche de 1 = son bas
            // approche) - permet a "Continuer" de revenir exactement ou la
            // lecture a ete arretee, pas juste en haut du verset/de
            // l'entree. Utile surtout sur les longues entrees de guide (BOM
            // Evidence...), sans effet notable sur les versets (courts).
            var scrollFrac = 0;
            if (current) {
                var rect = current.getBoundingClientRect();
                var h = current.offsetHeight || 1;
                scrollFrac = Math.max(0, Math.min(1, -rect.top / h));
            }
            // Un guide arrive via signet isole plusieurs entrees d'un meme
            // verset (v1, v1-2, v1-3...) avec Precedent/Suivant - on retient
            // aussi laquelle est affichee (index/total) pour l'afficher dans
            // "Continuer" (ex. "BOM Evidence 5/15").
            var entryIndex = null;
            var entryTotal = null;
            if (current && current.classList && current.classList.contains('guide-entry')) {
                var baseId = current.id.split('-')[0];
                var group = [];
                var allEntries = readingTrack.querySelectorAll('.guide-entry');
                for (var gi = 0; gi < allEntries.length; gi++) {
                    var gid = allEntries[gi].id;
                    if (gid === baseId || gid.indexOf(baseId + '-') === 0) group.push(allEntries[gi]);
                }
                if (group.length > 1) {
                    for (var pi = 0; pi < group.length; pi++) {
                        if (group[pi] === current) { entryIndex = pi; entryTotal = group.length; break; }
                    }
                }
            }
            // document.title contient deja "NomDuLivre Chapitre N" (Livre de
            // Mormon, voir chapter_display_title cote Python) ou "NomDuLivre
            // N" (pages de guide) - h2 seul serait insuffisant pour
            // identifier le livre dans "Continuer".
            var h2 = document.querySelector('h2');
            var h1 = document.querySelector('h1');
            // Sur une page de guide, le <title>/h2 vient de la source brute
            // du guide (ex. "1 Nephi 1", sans accent) alors que le <h1> est
            // deja passe par book_display_title (ex. "1 Néphi", accentue,
            // meme nom que le reste du site) - utiliser h1+data-chapter-idx
            // pour "Continuer" plutot que de re-parser un titre non fiable.
            var guideBook = null;
            var guideChapter = readingTrack.getAttribute('data-chapter-idx');
            if (guideChapter) guideBook = h1 ? h1.textContent.trim() : null;
            // Position globale (1..BOM_TOTAL_CHAPTERS) posee uniquement sur
            // les volumes francais/tahitien (data-global-chapter, cf.
            // BOM_CHAPTER_GLOBAL_INDEX cote Python) - sert au badge de
            // pourcentage sur le bouton "Continuer" de l'accueil, absent
            // pour les guides (pas de notion de "total" comparable).
            var globalChapterAttr = readingTrack.getAttribute('data-global-chapter');
            var globalChapter = globalChapterAttr ? parseInt(globalChapterAttr, 10) : null;
            var all = {};
            try { all = JSON.parse(localStorage.getItem(READING_STORAGE_KEY)) || {}; } catch (e) {}
            // Pas encore engage sur ce volume et aucune entree preexistante
            // a rafraichir (ex. retour via "Continuer") - ne pas en creer
            // une juste parce que la page a ete ouverte.
            if (!hasEngaged && !all[volumeKey]) return;
            all[volumeKey] = {
                volumeTitle: volumeTitle,
                href: location.pathname + (current ? '#' + current.id : ''),
                chapterTitle: document.title || (h2 ? h2.textContent.trim() : (h1 ? h1.textContent.trim() : '')),
                itemId: current ? current.id : null,
                scrollFrac: scrollFrac,
                entryIndex: entryIndex,
                entryTotal: entryTotal,
                guideBook: guideBook,
                guideChapter: guideChapter,
                globalChapter: globalChapter
            };
            localStorage.setItem(READING_STORAGE_KEY, JSON.stringify(all));
        }
        window.addEventListener('scroll', function() {
            hasEngaged = true;
            clearTimeout(saveTimer);
            saveTimer = setTimeout(saveReadingPosition, 400);
        });
        window.addEventListener('pagehide', saveReadingPosition);
        // pagehide seul n'est pas fiable pour capturer la sortie sur mobile
        // (balayage bord-gauche vers l'accueil, mise en arriere-plan/
        // fermeture de l'app) - meme raison que commitReadingTime plus haut,
        // qui utilise deja ce signal. Sans ca, pendant le defilement
        // automatique continu (readingTrack change de chapitre sans jamais
        // declencher de scroll "final" propre), une sortie via ce chemin
        // pouvait laisser "Continuer" sur la derniere position debattue
        // (potentiellement plusieurs chapitres en retard) plutot que le
        // verset reellement atteint.
        document.addEventListener('visibilitychange', function() {
            if (document.visibilityState === 'hidden') {
                clearTimeout(saveTimer);
                saveReadingPosition();
            }
        });
        // Delai pour laisser le navigateur finir son scroll natif vers
        // l'ancre #vN (ex. arrivee via "Continuer la lecture") avant de
        // capturer/ecraser la position - sinon on lit "haut de page" trop tot.
        setTimeout(saveReadingPosition, 150);

        // Retour precis via "Continuer" : une fois l'ancre native (et
        // l'isolation eventuelle d'une entree de guide, deja executee plus
        // haut dans ce script) en place, ajuste le defilement fin a la
        // fraction sauvegardee - pour retomber exactement ou la lecture
        // avait ete arretee, pas juste en haut du verset/de l'entree. Lu
        // AVANT le setTimeout ci-dessus pour ne pas etre ecrase par la
        // re-sauvegarde qu'il declenche des l'arrivee sur la page.
        if (location.hash) {
            var hashId = location.hash.slice(1);
            var savedForFine = null;
            try {
                var allFine = JSON.parse(localStorage.getItem(READING_STORAGE_KEY)) || {};
                savedForFine = allFine[volumeKey];
            } catch (e) {}
            if (savedForFine && savedForFine.itemId === hashId && typeof savedForFine.scrollFrac === 'number') {
                setTimeout(function() {
                    var el = document.getElementById(hashId);
                    if (!el) return;
                    var rect = el.getBoundingClientRect();
                    var h = el.offsetHeight || 0;
                    var targetY = window.scrollY + rect.top + savedForFine.scrollFrac * h;
                    window.scrollTo({ top: Math.max(0, targetY), behavior: 'auto' });
                }, 300);
            }
        }
    }

    // Temps de lecture cumule (tous volumes, cf. commitReadingTime plus
    // haut) - charge une fois ici, partage entre le bloc francais/tahitien/
    // guides (continueSlot) et le bloc Conference generale analogie
    // (continueAnalogySlot, page distincte) plus bas.
    var readingTimesAll = {};
    try { readingTimesAll = JSON.parse(localStorage.getItem('bukaAMoromona:readingTime')) || {}; } catch (e) {}
    function formatReadingTime(ms) {
        var totalMinutes = Math.floor((ms || 0) / 60000);
        if (totalMinutes < 1) return null;
        var totalHours = Math.floor(totalMinutes / 60);
        var m = totalMinutes % 60;
        if (totalHours < 1) return m + ' min';
        if (totalHours < 24) return totalHours + 'h' + (m < 10 ? '0' : '') + m;
        // Au-dela de 24h, granularite jour+heure (pas de minutes) - reste
        // court et lisible dans le badge, meme sur mobile.
        var d = Math.floor(totalHours / 24);
        var h = totalHours % 24;
        return d + 'j ' + h + 'h';
    }

    // Page d'accueil : une ligne "Continuer la lecture" par volume ayant une
    // position enregistree.
    var continueSlot = document.getElementById('continue-reading-slot');
    if (continueSlot) {
        // Le navigateur (surtout Chrome mobile/Android) peut restaurer cette
        // page depuis le bfcache (retour arriere) sans jamais re-executer ce
        // script - les boutons "Continuer" affiches restent alors figes tels
        // qu'ils etaient AVANT une visite de guide, meme si le localStorage
        // a ete mis a jour entre-temps (ex. Continuer efface via "Chapitre
        // precedent/suivant" - cf. clearContinueForThisGuide plus haut).
        // pageshow avec persisted=true detecte ce cas et force un rechargement
        // frais plutot que de laisser un contenu perime affiche.
        window.addEventListener('pageshow', function(event) {
            if (event.persisted) location.reload();
        });
        // Francais/tahitien (accordeon d'accueil) + les 7 guides/signets
        // (GUIDE_LABELS, meme cle que le popover de filtre de signets) -
        // un Continuer par volume/signet ayant une position sauvegardee.
        var HOME_VOLUME_KEYS = ['french', 'tahitian'];
        var HOME_VOLUME_PREFIX = { french: 'FR', tahitian: 'TAH' };
        var GUIDE_LABELS = __GUIDE_LABELS_JSON__;
        var savedAll = {};
        try { savedAll = JSON.parse(localStorage.getItem(READING_STORAGE_KEY)) || {}; } catch (e) {}

        Object.keys(savedAll).forEach(function(key) {
            var saved = savedAll[key];
            if (!saved || !saved.href) return;
            var isGuide = Object.prototype.hasOwnProperty.call(GUIDE_LABELS, key);
            if (HOME_VOLUME_KEYS.indexOf(key) === -1 && !isGuide) return;

            var link = document.createElement('a');
            link.className = 'continue-reading';
            link.href = saved.href;

            if (isGuide) {
                link.classList.add('continue-' + key);
                var verseMatch = /^v(\\d+)/.exec(saved.itemId || '');
                // guideBook/guideChapter (h1 + data-chapter-idx, captures a
                // la sauvegarde) plutot que de re-parser chapterTitle - evite
                // l'accent manquant du titre brut de page de guide ("1
                // Nephi" vs le "1 Néphi" du h1, deja passe par
                // book_display_title comme le reste du site).
                var ref = (saved.guideBook && saved.guideChapter && verseMatch)
                    ? (saved.guideBook + ' ' + saved.guideChapter + ':' + verseMatch[1])
                    : saved.chapterTitle;
                var prefix = __COMPACT_LANG_PREFIX__ ? 'FR — ' : '';
                var entrySuffix = (saved.entryTotal && saved.entryTotal > 1)
                    ? ' ' + (saved.entryIndex + 1) + '/' + saved.entryTotal
                    : '';
                var textSpan1 = document.createElement('span');
                textSpan1.className = 'continue-reading-text';
                textSpan1.textContent = 'Continuer - ' + prefix + ref + ' · ' + GUIDE_LABELS[key] + entrySuffix;
                link.appendChild(textSpan1);
                // Temps de lecture cumule - partage avec le Livre de
                // Mormon francais (meme bucket "french", cf.
                // readingTimeBucket plus haut) - pas de % ici (pas de
                // notion de progression comparable au Livre de Mormon).
                var guideTimeLabel = formatReadingTime(readingTimesAll['french']);
                if (guideTimeLabel) {
                    var guideBadge = document.createElement('span');
                    guideBadge.className = 'continue-reading-badge';
                    guideBadge.textContent = guideTimeLabel;
                    link.appendChild(guideBadge);
                }
            } else {
                link.classList.add('continue-' + key);
                var verseMatch2 = /^v(\\d+)$/.exec(saved.itemId || '');
                var mainText2;
                if (__COMPACT_CONTINUE__ && verseMatch2) {
                    // chapterTitle = document.title = 'NomDuLivre Chapitre N'
                    // (francais) ou 'NomDuLivre Pene N' (tahitien, chapters-tah).
                    var m2 = /^(.*) (?:Chapitre|Pene) (\\d+)$/.exec(saved.chapterTitle || '');
                    var ref2 = m2 ? (m2[1] + ' ' + m2[2] + ':' + verseMatch2[1]) : saved.chapterTitle;
                    var prefix2 = __COMPACT_LANG_PREFIX__ ? (HOME_VOLUME_PREFIX[key] + ' — ') : '';
                    mainText2 = 'Continuer - ' + prefix2 + ref2;
                } else {
                    var suffix2 = verseMatch2 ? (', verset ' + verseMatch2[1]) : '';
                    mainText2 = 'Continuer — ' + saved.volumeTitle + ' : ' + saved.chapterTitle + suffix2;
                }
                var textSpan2 = document.createElement('span');
                textSpan2.className = 'continue-reading-text';
                textSpan2.textContent = mainText2;
                link.appendChild(textSpan2);
                // Badge de progression (% de BOM_TOTAL_CHAPTERS atteint) -
                // uniquement quand la position enregistree porte une
                // position globale (volumes francais/tahitien, pas guides).
                if (typeof saved.globalChapter === 'number' && saved.globalChapter > 0) {
                    var pct = Math.round(saved.globalChapter / __BOM_TOTAL_CHAPTERS__ * 100);
                    pct = Math.max(1, Math.min(100, pct));
                    var timeLabel = formatReadingTime(readingTimesAll[key]);
                    var badge = document.createElement('span');
                    badge.className = 'continue-reading-badge';
                    badge.textContent = timeLabel ? (pct + '% · ' + timeLabel) : (pct + '%');
                    link.appendChild(badge);
                }
            }
            continueSlot.appendChild(link);
        });
    }

    // Page "Conference generale analogie" : un seul bouton "Continuer" (pas de
    // variante FR/TAH ici, un seul volume) vers le dernier discours visite.
    var continueAnalogySlot = document.getElementById('continue-analogy-slot');
    if (continueAnalogySlot) {
        var savedAnalogyAll = {};
        try { savedAnalogyAll = JSON.parse(localStorage.getItem(READING_STORAGE_KEY)) || {}; } catch (e) {}
        var savedAnalogy = savedAnalogyAll['conference-analogies'];
        if (savedAnalogy && savedAnalogy.href) {
            var analogyLink = document.createElement('a');
            analogyLink.className = 'continue-reading';
            analogyLink.href = savedAnalogy.href;
            var analogyTextSpan = document.createElement('span');
            analogyTextSpan.className = 'continue-reading-text';
            analogyTextSpan.textContent = 'Continuer — ' + savedAnalogy.chapterTitle;
            analogyLink.appendChild(analogyTextSpan);
            var analogyTimeLabel = formatReadingTime(readingTimesAll['conference-analogies']);
            if (analogyTimeLabel) {
                var analogyBadge = document.createElement('span');
                analogyBadge.className = 'continue-reading-badge';
                analogyBadge.textContent = analogyTimeLabel;
                analogyLink.appendChild(analogyBadge);
            }
            continueAnalogySlot.appendChild(analogyLink);
        }
    }

    // Recherche plein texte "Conference generale analogie" : index JSON charge
    // a la premiere interaction, ET entre termes, insensible aux accents/casse.
    var analogySearchRoot = document.getElementById('analogy-search');
    if (analogySearchRoot) {
        var asInput = document.getElementById('analogy-search-input');
        var asClear = document.getElementById('analogy-search-clear');
        var asFilters = document.getElementById('analogy-search-filters');
        var asScope = document.getElementById('analogy-search-scope');
        var asSort = document.getElementById('analogy-search-sort');
        var asStatus = document.getElementById('analogy-search-status');
        var asResults = document.getElementById('analogy-search-results');
        var asMore = document.getElementById('analogy-search-more');
        var asBrowse = document.getElementById('analogy-browse');
        var asData = null, asLoading = false, asMatches = [], asShown = 0, asTerms = [], asTimer = null;
        var AS_PAGE = 30;

        function asNorm(t) {
            return String(t).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/œ/g, 'oe').replace(/æ/g, 'ae');
        }
        function asEsc(t) {
            return String(t).replace(/[&<>"]/g, function(c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; });
        }
        // Surligne les termes en gardant le texte d'origine : on normalise
        // caractere par caractere et on garde une table normalise -> original.
        function asHighlight(text) {
            if (!asTerms.length) return asEsc(text);
            var map = [], norm = '';
            for (var i = 0; i < text.length; i++) {
                var n = asNorm(text.charAt(i));
                for (var j = 0; j < n.length; j++) { norm += n.charAt(j); map.push(i); }
            }
            var flags = new Array(text.length + 1).fill(false);
            asTerms.forEach(function(term) {
                var from = 0, at;
                while ((at = norm.indexOf(term, from)) !== -1) {
                    for (var k = at; k < at + term.length; k++) flags[map[k]] = true;
                    from = at + term.length;
                }
            });
            var out = '', open = false;
            for (var c = 0; c < text.length; c++) {
                if (flags[c] && !open) { out += '<mark>'; open = true; }
                if (!flags[c] && open) { out += '</mark>'; open = false; }
                out += asEsc(text.charAt(c));
            }
            if (open) out += '</mark>';
            return out;
        }
        function asLoad(cb) {
            if (asData) { cb(); return; }
            if (asLoading) { asPending = cb; return; }
            asLoading = true;
            asStatus.textContent = 'Chargement de l’index…';
            fetch(analogySearchRoot.getAttribute('data-index')).then(function(r) { return r.json(); }).then(function(rows) {
                rows.forEach(function(r, idx) {
                    r.n = idx;
                    r.fa = asNorm(r.a); r.fg = asNorm(r.g);
                    r.fs = asNorm(r.s + ' ' + r.t + ' ' + r.i); r.fh = asNorm(r.h);
                });
                asData = rows; asLoading = false; asStatus.textContent = '';
                var next = asPending; asPending = null;
                cb(); if (next && next !== cb) next();
            }).catch(function() {
                asLoading = false;
                asStatus.textContent = 'Impossible de charger l’index de recherche (hors ligne ?).';
            });
        }
        var asPending = null;
        function asRun() {
            var q = asInput.value.trim();
            asClear.hidden = !q;
            asTerms = asNorm(q).split(/\\s+/).filter(function(t) { return t.length > 0; });
            if (!asTerms.length) {
                asFilters.hidden = true; asResults.innerHTML = ''; asMore.hidden = true;
                asStatus.textContent = ''; asBrowse.hidden = false; return;
            }
            asLoad(asCompute);
        }
        function asCompute() {
            var q = asInput.value.trim();
            if (!asTerms.length) return;
            var scope = asScope.value;
            var phrase = asTerms.join(' ');
            asMatches = [];
            asData.forEach(function(r) {
                var hay = scope === 'analogie' ? r.fa : scope === 'signif' ? r.fg : scope === 'speaker' ? r.fs
                    : scope === 'theme' ? r.fh : (r.fh + ' ' + r.fa + ' ' + r.fg + ' ' + r.fs);
                for (var i = 0; i < asTerms.length; i++) if (hay.indexOf(asTerms[i]) === -1) return;
                var score = 0;
                if (r.fh.indexOf(phrase) !== -1) score += 6;
                if (r.fs.indexOf(phrase) !== -1) score += 4;
                if (r.fa.indexOf(phrase) !== -1) score += 3;
                if (r.fg.indexOf(phrase) !== -1) score += 2;
                asTerms.forEach(function(t) {
                    if (r.fh.indexOf(t) !== -1) score += 2;
                    if (r.fa.indexOf(t) !== -1) score += 1;
                });
                asMatches.push({r: r, s: score});
            });
            var sort = asSort.value;
            asMatches.sort(function(x, y) {
                if (sort === 'new') return y.r.k.localeCompare(x.r.k) || x.r.n - y.r.n;
                if (sort === 'old') return x.r.k.localeCompare(y.r.k) || x.r.n - y.r.n;
                return y.s - x.s || y.r.k.localeCompare(x.r.k) || x.r.n - y.r.n;
            });
            asFilters.hidden = false; asBrowse.hidden = true;
            asResults.innerHTML = ''; asShown = 0;
            asStatus.textContent = asMatches.length === 0 ? 'Aucun résultat pour « ' + q + ' ».'
                : asMatches.length + ' résultat' + (asMatches.length > 1 ? 's' : '');
            asRender();
        }
        function asRender() {
            var end = Math.min(asShown + AS_PAGE, asMatches.length), html = '';
            for (var i = asShown; i < end; i++) {
                var r = asMatches[i].r;
                html += '<div class="analogy-card"><span class="analogy-theme-tag">' + asHighlight(r.h) + '</span>'
                    + '<p class="analogy-meta">' + asEsc(r.i) + ' — ' + asHighlight(r.s) + ' · ' + asHighlight(r.t) + '</p>'
                    + '<p class="analogy-text"><strong>L’analogie :</strong> ' + asHighlight(r.a) + '</p>'
                    + '<p class="analogy-signif"><strong>Signification :</strong> ' + asHighlight(r.g) + '</p>'
                    + '<a class="analogy-link" href="' + asEsc(r.l) + '" target="_blank" rel="noopener noreferrer">Voir le discours ↗</a>'
                    + '<a class="analogy-search-open" href="' + asEsc(r.u) + '">Ouvrir dans le recueil</a></div>';
            }
            asResults.insertAdjacentHTML('beforeend', html);
            asShown = end;
            asMore.hidden = asShown >= asMatches.length;
            if (!asMore.hidden) asMore.textContent = 'Afficher plus (' + (asMatches.length - asShown) + ' restants)';
        }
        asInput.addEventListener('focus', function() { asLoad(function() {}); }, {once: true});
        asInput.addEventListener('input', function() { clearTimeout(asTimer); asTimer = setTimeout(asRun, 180); });
        asInput.addEventListener('keydown', function(e) {
            if (e.key === 'Escape') { asInput.value = ''; asRun(); }
            if (e.key === 'Enter') { clearTimeout(asTimer); asRun(); }
        });
        asScope.addEventListener('change', asRun);
        asSort.addEventListener('change', asRun);
        asMore.addEventListener('click', asRender);
        asClear.addEventListener('click', function() { asInput.value = ''; asRun(); asInput.focus(); });
        document.addEventListener('keydown', function(e) {
            if (e.key === '/' && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
                e.preventDefault(); asInput.focus();
            }
        });
    }
});

if ('serviceWorker' in navigator) {
    window.addEventListener('load', function() {
        navigator.serviceWorker.register('__SW_PATH__').catch(function() {});
    });
}
'''
js_content = js_content.replace('__SW_PATH__', SITE_BASE + '/sw.js')
js_content = js_content.replace('__COMPACT_CONTINUE__', 'true' if SITE_COMPACT_CONTINUE else 'false')
js_content = js_content.replace('__COMPACT_LANG_PREFIX__', 'true' if SITE_TAHITIEN else 'false')
js_content = js_content.replace('__GUIDE_LABELS_JSON__', json.dumps(GUIDE_BOOKMARK_LABELS, ensure_ascii=False))
js_content = js_content.replace('__BOM_TOTAL_CHAPTERS__', str(BOM_TOTAL_CHAPTERS))

write('script.js', js_content)

# Cache-busting : sans ca, le navigateur (et le CDN de GitHub Pages) peut
# continuer a servir un ancien script.js/styles.css en cache apres un
# deploy, donnant l'impression qu'un fix ne "marche pas" alors qu'il est
# bien en ligne. Version = hash du contenu, ajoutee en ?v= sur toutes les
# pages generees. styles.css n'avait jamais ce traitement (seul script.js
# l'avait) - ajoute le 2026-08-16 apres qu'un fix de couleur CSS soit reste
# invisible chez l'utilisateur a cause du cache navigateur.
import hashlib
script_version = hashlib.md5(js_content.encode('utf-8')).hexdigest()[:8]
css_version = hashlib.md5(css_content.encode('utf-8')).hexdigest()[:8]
for root, dirs, files in os.walk('.'):
    dirs[:] = [d for d in dirs if d != '.git']
    for fname in files:
        if not fname.endswith('.html'):
            continue
        fpath = os.path.join(root, fname)
        with open(fpath, 'r', encoding='utf-8') as f:
            content = f.read()
        new_content = content.replace('script.js"', f'script.js?v={script_version}"')
        new_content = new_content.replace('styles.css"', f'styles.css?v={css_version}"')
        if new_content != content:
            with open(fpath, 'w', encoding='utf-8') as f:
                f.write(new_content)

# --- PWA : manifest, service worker, page hors-ligne --------------------
#
# GitHub Pages sert ce repo (Ariinui.github.io) directement a la racine du
# domaine, et le mirroir "Etude" (tematauira/tematauira.github.io) a la
# racine de son propre domaine egalement - SITE_BASE='' dans les deux cas.
# Reste prefixable via SITE_BASE si un futur mirroir etait servi sous un
# sous-chemin - tous les chemins absolus sont prefixes par SITE_BASE,
# contrairement a styles.css/script.js qui restent en relatif.
manifest_content = f'''{{
  "id": "{SITE_BASE}/",
  "name": "{SITE_NAME}",
  "short_name": "{SITE_NAME}",
  "description": "Livre de Mormon en francais et tahitien, avec guides d'etude",
  "start_url": "{SITE_BASE}/index.html",
  "scope": "{SITE_BASE}/",
  "display": "standalone",
  "background_color": "#f5f6f8",
  "theme_color": "#1b4d89",
  "lang": "fr",
  "icons": [
    {{ "src": "{SITE_BASE}/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any" }},
    {{ "src": "{SITE_BASE}/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any" }},
    {{ "src": "{SITE_BASE}/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }}
  ]
}}
'''
write('manifest.json', manifest_content)

offline_html = PAGE_HEAD.format(title='Hors ligne', styles_href='styles.css', script_href='script.js', lang='fr', extra_controls='')
offline_html += f'''
        <h1>Pas de connexion</h1>
        <p>Cette page n'a pas encore ete visitee hors-ligne. Reconnecte-toi pour la charger une premiere fois, elle restera ensuite disponible hors-ligne.</p>
        <p><a href="{SITE_BASE}/index.html">Retour a la bibliotheque</a></p>
'''
offline_html += PAGE_TAIL
write('offline.html', offline_html)

# Portee "legere" demandee par l'utilisateur : pas de precache des ~2400
# pages generees. Coquille (shell) en cache-first des l'installation ;
# le reste passe en network-first, chaque page visitee avec succes est
# alors mise en cache pour un futur acces hors-ligne (RUNTIME_CACHE).
shell_assets = [
    f'{SITE_BASE}/',
    f'{SITE_BASE}/index.html',
    f'{SITE_BASE}/styles.css?v={css_version}',
    f'{SITE_BASE}/script.js?v={script_version}',
    f'{SITE_BASE}/manifest.json',
    f'{SITE_BASE}/offline.html',
    f'{SITE_BASE}/icons/icon-192.png',
    f'{SITE_BASE}/icons/icon-512.png',
    f'{SITE_BASE}/icons/apple-touch-icon.png',
]

sw_content = '''const SHELL_CACHE = '__SHELL_CACHE_NAME__';
const RUNTIME_CACHE = '__RUNTIME_CACHE_NAME__';
const SHELL_ASSETS = __SHELL_ASSETS__;

self.addEventListener('install', function(event) {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then(function(cache) { return cache.addAll(SHELL_ASSETS); })
      .then(function() { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function(event) {
  event.waitUntil(
    caches.keys().then(function(names) {
      return Promise.all(
        names
          .filter(function(name) { return name !== SHELL_CACHE && name !== RUNTIME_CACHE; })
          .map(function(name) { return caches.delete(name); })
      );
    }).then(function() { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function(event) {
  var request = event.request;
  if (request.method !== 'GET' || new URL(request.url).origin !== self.location.origin) {
    return;
  }
  event.respondWith(
    fetch(request).then(function(response) {
      if (response && response.ok) {
        var copy = response.clone();
        caches.open(RUNTIME_CACHE).then(function(cache) { cache.put(request, copy); });
      }
      return response;
    }).catch(function() {
      return caches.match(request).then(function(cached) {
        if (cached) return cached;
        if (request.mode === 'navigate') return caches.match('__OFFLINE_PATH__');
        return undefined;
      });
    })
  );
});
'''
sw_content = sw_content.replace('__SHELL_ASSETS__', json.dumps(shell_assets))
sw_content = sw_content.replace('__SHELL_CACHE_NAME__', f'{SITE_CACHE}-shell-v1')
sw_content = sw_content.replace('__RUNTIME_CACHE_NAME__', f'{SITE_CACHE}-runtime-v1')
sw_content = sw_content.replace('__OFFLINE_PATH__', f'{SITE_BASE}/offline.html')
write('sw.js', sw_content)

print('PWA : manifest.json, sw.js, offline.html generes.')
