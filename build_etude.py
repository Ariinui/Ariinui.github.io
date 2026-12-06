"""Etudes de chiasmes (index BYU) -> page d'etude du livre + bouton « Chiasmes » des chapitres.

Usage : python build_etude.py etudes_spec.txt

Format d'un bloc (separes par une ligne « == ») :
    @ Jacob 2 1-4 | 2:1-4 | Wyatt, 1 Nephi-Alma, 137 | ABCCBA
    titre: Le fardeau de Jacob devant le peuple
    intro: Une ou deux phrases de contexte.
    A|premiers mots exacts|correspondance proposee
    -|premiers mots exacts|            (texte hors chiasme d'un demi-verset, sans lettre)
    ...
    coeur: ...
    christ: ...
    question: ...
Ligne d'en-tete : code livre, chapitre, versets ENTIERS | reference de l'index (ex. 2:14b-21) | auteur(s) de l'index | motif.
Python coupe le texte exact du site (build_chiasmes.build), verifie qu'aucun mot ne manque,
met a jour chiasmes.json (bouton des chapitres) et la section de l'etude sur la page du livre
(entre <!--etude:ID--> et <!--/etude:ID-->, donc relancer remplace sans dupliquer).
"""
import html
import json
import re
import sys
import unicodedata

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from build_chiasmes import build  # noqa: E402

PAGES = {'1Ne': ('1-nephi-chiasmes.html', '1 Néphi', '1-ne'), '2Ne': ('2-nephi-chiasmes.html', '2 Néphi', '2-ne'),
         'Jacob': ('jacob-chiasmes.html', 'Jacob', 'jacob')}
INDEX_URL = 'https://byustudies.byu.edu/book-of-mormon-index.html'


def slug(s):
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '', s.split(',')[0].split(';')[0])


def prime(lab):
    return lab.replace("'", '′')


def parse(block):
    # nettoyage d'une reponse collee depuis ChatGPT : « \ » en fin de ligne, apostrophes typographiques des lettres
    lines = [l.rstrip().rstrip(chr(92)).rstrip() for l in block.strip().splitlines() if l.strip()]
    head = lines[0].lstrip('@').strip()
    loc, ref, author, pattern = [x.strip() for x in head.split('|')]
    meta, rows = {}, []
    for l in lines[1:]:
        m = re.match(r'(titre|intro|coeur|christ|question|note):\s*(.*)', l)
        if m:
            meta[m.group(1)] = m.group(2)
        else:
            lab, first, corr = (l.split('|') + ['', ''])[:3]
            rows.append((lab.strip().replace('′', "'").replace('’', "'"), first.strip(), corr.strip()))
    # lettres repetees a la suite (A A A ... A' A' A') -> A1 A2 A3 ... A1' A2' A3'
    out, i = [], 0
    while i < len(rows):
        j = i
        while j + 1 < len(rows) and rows[j + 1][0] == rows[i][0] and rows[i][0] != '-':
            j += 1
        for k in range(i, j + 1):
            lab = rows[k][0]
            if j > i:
                lab = lab.rstrip("'") + str(k - i + 1) + ("'" if lab.endswith("'") else '')
            out.append((lab,) + rows[k][1:])
        i = j + 1
    return loc, ref, author, pattern, meta, out


FORCE = '--force' in sys.argv


def check(loc, pattern, meta, rows):
    """Raison de rejet (str) ou '' si le bloc est exploitable."""
    if loc.split()[0] not in PAGES:
        return 'livre non gere (page a creer)'
    real = [r for r in rows if r[0] != '-']
    if len(real) < 2:
        return 'moins de 2 lignes'
    letters = ''.join(re.sub(r"[\d'()]", '', r[0]) for r in real).lower()
    pat = re.sub(r"[\d'()\s]", '', pattern).lower()
    if not re.fullmatch(r'[a-z]+', pat) or any(len(re.sub(r"[\d'()]", '', r[0])) != 1 for r in real):
        return 'lettres/motif non simples'
    if letters != pat:
        return 'lettres != motif'
    bad = sum(1 for r in real if not r[2] or re.search(r'hors chiasme|^reprise|^clôture|^reprise', r[2], re.I))
    if bad > len(real) * 0.3:
        return 'correspondances vides/placeholders'
    if not meta.get('titre') or not meta.get('coeur'):
        return 'titre/coeur manquant'
    return ''


def main(spec_path):
    raw = open(spec_path, encoding='utf-8').read()
    raw = raw[raw.find('@'):] if '@' in raw else raw  # texte parasite avant le 1er bloc
    blocks = [b for b in raw.split('\n==') if b.strip()]
    chi = json.load(open('chiasmes.json', encoding='utf-8'))
    have = {e['id'] for e in chi}
    pages, ok_blocks, rejected = {}, [], []
    for blk in blocks:
        if not blk.strip().startswith('@'):
            blk = blk[blk.find('@'):] if '@' in blk else blk
        if 'SAUT' in blk.strip().splitlines()[0]:
            print('saute (plusieurs chapitres) :', blk.strip().splitlines()[0])
            continue
        loc, ref, author, pattern, meta, rows = parse(blk)
        bk, chap, vr = loc.split()
        sfx = slug(author)
        why = check(loc, pattern, meta, rows)
        if not why and f"{loc.split()[0].lower()}{loc.split()[1]}_{loc.split()[2]}_{sfx}" in have and not FORCE:
            why = 'deja fait'
        if why:
            rejected.append(f'{ref} {author.split(",")[0]} : {why}')
            continue
        spec = f'{bk} {chap} {vr} #{sfx} | {author}\n' + '\n'.join(f'{l}|{f}' for l, f, _ in rows)
        c, err = build(spec)
        if not c:
            rejected.append(f'{ref} {author.split(",")[0]} : texte introuvable ({err[-40:]})')
            continue
        ok_blocks.append(blk.strip())
        c['pattern'] = pattern
        c['source'] = f'{author} — index BYU Studies ; découpage proposé d’après ce motif'
        chi = [e for e in chi if e['id'] != c['id']] + [c]
        page, bname, anchor = PAGES[bk]
        disp = f'{bname} {ref}'.replace('-', '–')
        # pivots = lignes de la plus haute lettre simple
        bases = [l.rstrip("'") for l, _ in c['lines'] if l != '-']
        top = max((b for b in bases if len(b) == 1 and b.isupper()), default=None)
        trs = ''
        for (lab, text), (_, _, corr) in zip(c['lines'], rows):
            if lab == '-':
                trs += (f'<tr class="hors"><td class="letter">—</td><td><em>{html.escape(text)}</em></td>'
                        f'<td>Texte du verset hors du chiasme.</td></tr>\n')
                continue
            cls = ' class="pivot"' if lab.rstrip("'") == top else ''
            trs += (f'<tr{cls}><td class="letter">{prime(lab)}</td><td>{html.escape(text)}</td>'
                    f'<td>{html.escape(corr)}</td></tr>\n')
        n = sum(1 for l, _ in c['lines'] if l != '-')
        sid = c['id']
        url_book = 'jacob' if bk == 'Jacob' else bk.lower().replace('ne', '-ne')
        sec = (f'<!--etude:{sid}--><section class="card" id="{anchor}-{ref.replace(":", "-")}-{sfx}">\n'
               f'<h2>{disp} — {html.escape(meta.get("titre", ""))}</h2>\n'
               f'<p class="source">{html.escape(author)} ; motif {pattern}. '
               f'<a href="{INDEX_URL}" target="_blank" rel="noopener">Consulter l’index de BYU Studies, entrée « {bname} {ref} »</a>.</p>\n'
               f'<p>{html.escape(meta.get("intro", ""))}</p>\n'
               f'<p class="note"><strong>Motif recensé : {pattern}.</strong> L’index de BYU Studies donne la référence, '
               f'l’auteur et le motif, mais pas le découpage du chercheur. Les {n} unités ci-dessous reprennent le texte '
               f'officiel exact, découpé d’après ce motif : c’est une reconstruction de lecture, pas le découpage original.</p>\n'
               '<table class="structure"><thead><tr><th>Élément</th><th>Texte du passage</th><th>Correspondance proposée</th></tr></thead><tbody>\n'
               f'{trs}</tbody></table>\n'
               + (f'<p><strong>Le cœur de la structure :</strong> {html.escape(meta["coeur"])}</p>\n' if meta.get('coeur') else '')
               + (f'<p><strong>Une lecture centrée sur Jésus-Christ :</strong> {html.escape(meta["christ"])}</p>\n' if meta.get('christ') else '')
               + (f'<p><strong>Question de méditation :</strong> {html.escape(meta["question"])}</p>\n' if meta.get('question') else '')
               + f'<p><strong>Texte scripturaire officiel :</strong> <a href="https://www.churchofjesuschrist.org/study/scriptures/bofm/{url_book}/{chap}?lang=fra" '
               f'target="_blank" rel="noopener">{bname} {chap}, version française de l’Église de Jésus-Christ des Saints des Derniers Jours</a>. '
               f'<a href="chapters-fr/chapter_{c["book_idx"]}_{chap}.html#v{c["verses"][0]}">Voir dans le chapitre (bouton « Chiasmes »)</a>.</p>\n'
               f'</section><!--/etude:{sid}-->\n')
        pages.setdefault(page, []).append((sid, sec))
        print('ok', disp, author.split(',')[0], pattern)
    json.dump(chi, open('chiasmes.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    open('etudes_ok.txt', 'w', encoding='utf-8').write('\n==\n'.join(ok_blocks) + ('\n' if ok_blocks else ''))
    print(f'{len(ok_blocks)} acceptes, {len(rejected)} rejetes')
    for r in rejected:
        print('  rejete:', r[:110])
    for page, secs in pages.items():
        t = open(page, encoding='utf-8').read()
        for sid, sec in secs:
            pat = re.compile(re.escape(f'<!--etude:{sid}-->') + '.*?' + re.escape(f'<!--/etude:{sid}-->') + r'\n?', re.S)
            if pat.search(t):
                t = pat.sub(lambda m: sec, t)
            else:  # avant le catalogue BYU s'il existe, sinon avant </main>
                at = t.find('<!--catalogue-byu-->')
                at = at if at >= 0 else t.find('</main>')
                t = t[:at] + sec + t[at:]
        open(page, 'w', encoding='utf-8').write(t)


if __name__ == '__main__':
    main(sys.argv[1])
