"""Ajoute (ou remplace) le catalogue complet de l'index BYU d'un livre dans sa page d'etude.

Usage : python build_catalogue.py "II Nephi" 2-nephi-chiasmes.html "2 Néphi"
Source : Desktop/chiasme.txt (copie de l'index BYU Studies, book-of-mormon-index.html).
Le moteur JS (recherche, filtre par chapitre, « Afficher davantage ») est repris de 1-nephi-chiasmes.html.
"""
import json
import re
import sys

BYU_TXT = 'byu_index.txt'  # copie de l'index BYU (Desktop/chiasme.txt a ete ecrase le 2026-12-05)
BOOKS = ['General', 'I Nephi', 'II Nephi', 'Jacob', 'Enos', 'Jarom', 'Omni', 'Words of Mormon',
         'Mosiah', 'Alma', 'Helaman', 'III Nephi', 'IV Nephi', 'Mormon', 'Ether', 'Moroni']
START, END = '<!--catalogue-byu-->', '<!--/catalogue-byu-->'
CSS = ('.controls{display:flex;gap:9px;flex-wrap:wrap;margin:14px 0}.controls input{flex:1;min-width:220px}'
       '.controls input,.controls select{font:inherit;padding:10px 12px;border:1px solid #bac7d3;border-radius:8px;background:white}'
       '#results .entry{border-top:1px solid var(--line);padding:11px 2px}summary{cursor:pointer;font-weight:700;color:#18364d}'
       '.detail{padding:8px 10px;color:#435264;overflow-wrap:anywhere}#count{font-size:.92rem;color:var(--muted)}'
       '#more{padding:10px 15px;border:0;border-radius:8px;background:#18364d;color:white;font:inherit;cursor:pointer}')


def entries_for(book):
    out, cur = [], None
    for line in open(BYU_TXT, encoding='utf-8', errors='replace'):
        line = line.rstrip('\n')
        if '\t' not in line:
            if line.strip() in BOOKS:
                cur = line.strip()
            continue
        if cur == book:
            ref, src = line.split('\t', 1)
            out.append({'ref': ref.strip(), 'source': src.strip()})
    return out


def main(book, page, label):
    ents = entries_for(book)
    t = open(page, encoding='utf-8').read()
    # retire un ancien catalogue
    t = re.sub(re.escape(START) + '.*?' + re.escape(END), '', t, flags=re.S)
    book_re = re.escape(book).replace('\\ ', ' ')
    js = ("const entries=" + json.dumps(ents, ensure_ascii=False).replace('</', '<\\/') + ";"
          "const RX=new RegExp('(?:" + book_re + " )?(\\\\d+)','i');"
          "const q=document.getElementById('q'),ch=document.getElementById('ch'),res=document.getElementById('results'),count=document.getElementById('count'),more=document.getElementById('more');"
          "const chapOf=e=>{const m=e.ref.match(RX);return m?m[1]:'Autres'};"
          "const chapters=[...new Set(entries.map(chapOf))];"
          "for(const c of chapters){let o=document.createElement('option');o.value=c;o.textContent=c==='Autres'?c:'Chapitre '+c;ch.append(o)}"
          "let filtered=[],shown=0;"
          "function render(reset=true){if(reset){shown=0;res.innerHTML=''}const term=q.value.trim().toLowerCase();"
          "filtered=entries.filter(e=>(!ch.value||chapOf(e)===ch.value)&&(!term||(e.ref+' '+e.source).toLowerCase().includes(term)));"
          "for(const e of filtered.slice(shown,shown+75)){const d=document.createElement('details');d.className='entry';const s=document.createElement('summary');s.textContent=e.ref;const b=document.createElement('div');b.className='detail';b.textContent=e.source;d.append(s,b);res.append(d)}"
          "shown+=Math.min(75,filtered.length-shown);count.textContent=filtered.length+' entrée(s) — '+shown+' affichée(s)';more.style.display=shown<filtered.length?'inline-block':'none'}"
          "q.addEventListener('input',()=>render());ch.addEventListener('change',()=>render());more.addEventListener('click',()=>render(false));render();")
    block = (f'{START}<style>{CSS}</style><section class="card" id="catalogue">'
             f"<h2>Catalogue complet des entrées de {label} dans l'index BYU</h2>"
             f"<p>Les {len(ents)} entrées de la section {label} de l'index "
             '<a href="https://website-files-bucket.s3.us-west-2.amazonaws.com/assets/book-of-mormon-index.html" target="_blank" rel="noopener">BYU Studies — Index of Chiasmus</a>'
             ", références bibliographiques conservées telles quelles, sans fusionner les propositions de chercheurs différents. "
             "Une entrée du catalogue est une proposition recensée, pas une structure vérifiée.</p>"
             '<div class="controls"><input id="q" type="search" placeholder="Rechercher : 25:24, Parry, Welch, ABCDE…" aria-label="Rechercher">'
             '<select id="ch" aria-label="Filtrer par chapitre"><option value="">Tous les chapitres</option></select></div>'
             '<p id="count" aria-live="polite"></p><div id="results"></div><button id="more" style="display:none">Afficher davantage</button></section>'
             f'<script>{js}</script>{END}')
    assert t.count('</main>') == 1, 'page sans </main>'
    t = t.replace('</main>', block + '\n</main>')
    open(page, 'w', encoding='utf-8').write(t)
    print(f'{page}: {len(ents)} entrees')


if __name__ == '__main__':
    main(*sys.argv[1:4])
