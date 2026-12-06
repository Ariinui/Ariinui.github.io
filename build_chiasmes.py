# Construit chiasmes.json a partir d'une liste compacte : pour chaque
# chiasme, les etiquettes A/B/... et les 1ers mots de chaque ligne. Le texte
# est coupe dans le texte EXACT du site (chapters-fr), chaque ligne allant
# jusqu'au debut de la suivante. Un chiasme dont un debut de ligne est
# introuvable est ignore et signale. Les entrees deja dans chiasmes.json
# avec un autre id sont conservees.
import html, json, re, sys

BOOKS = {'1Ne': 1, '2Ne': 2, 'Jacob': 3, 'Enos': 4, 'Jarom': 5, 'Omni': 6, 'PdM': 7,
         'Mosiah': 8, 'Alma': 9, 'Hel': 10, '3Ne': 11, '4Ne': 12, 'Mormon': 13,
         'Ether': 14, 'Moroni': 15}
SRC = "Marcel Kahne, La Feuille d'Olivier, « Encore des chiasmes »"

SPEC = """
1Ne 1 1-3
A|ayant eu une
B|je fais les
C|Oui, je fais
D|des annales
E|dans la langue
F|consistant en la
E|et la langue
D|Et je sais
C|que je fais
B|et je les
A|et je les
==
1Ne 1 16
A|moi, Néphi
B|des choses que mon père
C|car il a
D|qu'il a vues
D|et dans des
C|et il a
B|qu'il a prophétisées
A|dont je ne
==
1Ne 2 4-5
A|Et il arriva
B|Et partit dans
C|Et il descendit
Ca|Près du rivage
Cb|Et il voyagea
C|Dans les régions
Ca|qui sont plus proches
Cb|Et il voyagea
B|Dans le désert
A|Avec sa famille
==
1Ne 4 33-35
A|Et je lui
B|qu'il n'avait
C|qu'il serait un
D|s'il descendait dans
E|Et je lui
F|de faire cette chose
F|et ne devons
E|à garder les
D|C'est pourquoi, si
C|tu auras une
B|Et il arriva
A|en entendant les
==
1Ne 13 26
A|elle a ôté de
B|beaucoup de parties
B|et il y
A|qu'elle a
==
1Ne 15 9-11
A|Et ils me
B|Voici, je leur dis
C|Comment se fait-il que vous vouliez
D|à cause de l'endurcissement
E|Ne vous souvenez
D|Si vous ne
C|et me demandez avec foi
B|étant diligents
A|Assurément ces choses
==
1Ne 17 36-39
A|Voici, le Seigneur
B|Et il suscite
Ba|une juste
Bc|et détruit
Bd|les nations
Be|des méchants
B|Et il emmène
Be|les justes
Bd|dans des pays
Bc|et les méchants
B|et il maudit
A|Il règne
==
1Ne 21 1
A|Écoutez, ô maison
B|Vous tous qui
C|Et chassés
D|à cause de
B|Vous tous qui
C|qui êtes dispersés
A|Qui êtes de
==
1Ne 22 26
A|Et à cause
B|Satan n'a pas
C|c'est pourquoi, il
B|car il n'a
A|car celui-ci demeure
==
2Ne 25 24-27
A|Et en dépit
Aa|nous gardons la loi de Moïse
Ab|jusqu'à ce que
Ac|Car c'est à
B|c'est pourquoi, la loi
Ba|et nous sommes
Bb|Cependant, nous gardons
C|Et nous parlons
C|et nous écrivons
B|C'est pourquoi, nous
Ba|ils attendent cette
Ac|et sachent à quelle
Ab|Et que lorsque
Aa|dans le Christ
A|lorsque la loi devra
==
Jacob 4 9
A|c'est par le pouvoir
B|que l'homme est
B|laquelle terre
A|par le pouvoir
==
Mosiah 3 1-3
A|Voici, j'ai des
B|ce qui va
C|Et les choses que je vais
D|m'ont été révélées
E|Et il me
F|et je m'éveillai
E|Et il me
D|et entends les
C|que je vais
B|car voici, je
A|t'annoncer la bonne
==
Mosiah 3 18-19
A|ne s'humilient
B|et ne deviennent
C|et ne croient
D|car l'homme naturel
E|est ennemi de
F|et l'est depuis
F|et le sera
E|à moins qu'il
D|ne se rende
C|et ne devienne un
B|et ne devienne semblable
A|soumis, doux, humble
==
Mosiah 5 10-12
A|quiconque ne prend
B|devra être appelé
C|c'est pourquoi, il
D|Et je voudrais
E|qui ne serait
F|si ce n'est par
F|c'est pourquoi, veillez
E|afin que le nom
D|Je voudrais que
C|afin de ne pas
B|mais que vous entendiez
A|et aussi le nom
==
Alma 34 19-26
A|Oui, humiliez vous
B|Criez vers lui lorsque
C|oui, pour tous
D|Criez vers lui dans vos maisons
E|Oui, criez vers lui contre la
E|Oui, criez vers lui contre le diable
D|Criez vers lui pour les cultures
C|Criez vers lui pour les troupeaux
B|de vos champs
A|Mais ce n'est
==
Alma 41 13-15
A|du mot restauration
B|le mal au
w1w2|le bien à
x1x2|le droit à
y1y2|le juste à
z1z2|le miséricordieux à
C|C'est pourquoi, mon
z2|miséricordieux envers tes
y2|agis avec justice
x2|juge avec droiture
w2|et fais continuellement
z1|la miséricorde te
y1|la justice te
x1|un jugement droit
w1|le bien te
B|Car ce que
A|c'est pourquoi, le mot
==
Hel 3 24-26
A|Il y en
B|qui se joignirent
C|et furent baptisés
D|Et si grande
E|que les grands
D|Et il arriva
C|au point que
B|et unit à
A|oui, des dizaines
"""


def norm_map(s):
    # texte normalise (minuscules, apostrophes/traits d'union unifies,
    # espaces compactes) + index vers le texte original
    out, idx = [], []
    for i, ch in enumerate(s):
        c = ch.lower().replace('’', "'").replace('‘', "'")
        if c in '-‑' or c.isspace():
            c = ' '
        if c == ' ' and (not out or out[-1] == ' '):
            continue
        out.append(c); idx.append(i)
    return ''.join(out), idx


def verse_texts(book, chap):
    h = open(f'chapters-fr/chapter_{book}_{chap}.html', encoding='utf8').read()
    res = {}
    for m in re.finditer(r'<p class="verse-fr" id="v(\d+)"[^>]*>(.*?)</p>', h, re.S):
        t = re.sub(r'<button[^>]*chiasme-tag.*?</button>', '', m.group(2), flags=re.S)
        t = re.sub(r'<a class="bookmark.*?</a>', '', t, flags=re.S)
        t = re.sub(r'<sup>.*?</sup>', '', t, flags=re.S)
        res[int(m.group(1))] = html.unescape(re.sub(r'<[^>]+>', '', t)).strip()
    return res


def build(block):
    lines = [l for l in block.strip().splitlines() if l.strip()]
    head, _, src = lines[0].partition('|')
    _hp = head.split()
    suffix = next((t[1:] for t in _hp if t.startswith('#')), '')
    bk, chap, vr = [t for t in _hp if not t.startswith('#')]
    a, _, b = vr.partition('-')
    verses = list(range(int(a), int(b or a) + 1))
    book = BOOKS[bk]
    vt = verse_texts(book, int(chap))
    full = ' '.join(vt[v] for v in verses)
    nfull, idx = norm_map(full)
    labels, starts, pos, piv = [], [], 0, []
    for l in lines[1:]:
        lab, frag = l.split('|', 1)
        nf, _ = norm_map(frag.strip())
        k = nfull.find(nf, pos)
        if k < 0:
            return None, f'{lines[0]} : introuvable « {frag} »'
        if lab.endswith('*'):  # pivot marque a la main
            lab = lab[:-1]; piv.append(len(labels))
        labels.append(lab); starts.append(k); pos = k + len(nf)
    starts[0] = 0
    cuts = [idx[k] for k in starts] + [len(full)]
    # 2e occurrence d'une etiquette -> prime
    seen, out = set(), []
    for i, lab in enumerate(labels):
        shown = lab + "'" if (lab in seen and not lab.endswith("'") and lab != '-') else lab
        seen.add(lab)
        out.append([shown, full[cuts[i]:cuts[i + 1]].strip()])
    pattern = ''.join(l[0] for l in labels if l[0].isupper() and len(l.rstrip("'")) == 1)
    cid = f'{bk.lower()}{chap}_{vr}' + (f'_{suffix}' if suffix else '')
    return {'id': cid, 'book_idx': book, 'chapter': int(chap), 'verses': verses,
            'pattern': pattern, 'source': src.strip() or SRC, 'lines': out,
            **({'pivots': piv} if piv else {})}, None


if __name__ == '__main__':
    try:
        existing = json.load(open('chiasmes.json', encoding='utf8'))
    except FileNotFoundError:
        existing = []
    new, errs = [], []
    spec = SPEC
    # Fichier optionnel : chiasmes_spec.txt (meme format, colle depuis une autre IA)
    try:
        spec += '\n==\n' + open('chiasmes_spec.txt', encoding='utf8').read()
    except FileNotFoundError:
        pass
    for blk in spec.split('=='):
        if not blk.strip():
            continue
        c, e = build(blk)
        (new.append(c) if c else errs.append(e))
    ids = {c['id'] for c in new}
    keep = [c for c in existing if c['id'] not in ids]
    json.dump(keep + new, open('chiasmes.json', 'w', encoding='utf8'), ensure_ascii=False, indent=1)
    print(f'{len(new)} chiasmes construits, {len(keep)} conserves')
    for e in errs:
        print('IGNORE', e)
