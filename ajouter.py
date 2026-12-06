"""Tout en une commande : etudes_a_ajouter.txt -> etudes + bouton -> regeneration -> push. Sortie courte."""
import subprocess as sp
import sys

A, S = 'etudes_a_ajouter.txt', 'etudes_spec.txt'
r = sp.run([sys.executable, '-X', 'utf8', 'build_etude.py', A], capture_output=True, text=True, encoding='utf-8')
print(r.stdout.strip(), r.stderr.strip()[-300:])
if r.returncode:
    sys.exit('Arret (erreur script).')
a = open('etudes_ok.txt', encoding='utf-8').read().strip()
if not a:
    sys.exit('rien d accepte')
open(S, 'a', encoding='utf-8').write('==\n' + a + '\n')
open(A, 'w', encoding='utf-8').write('')
g = sp.run([sys.executable, '-I', '-X', 'utf8', 'generate_pages.py'], capture_output=True, text=True, encoding='utf-8')
if g.returncode:
    sys.exit('generation en echec : ' + g.stderr[-300:])
if 'href="chiasmes.html"' not in open('index.html', encoding='utf-8').read():
    sys.exit('bouton accueil manquant, rien pousse')
for c in (['git', 'pull', '-q', '--ff-only'], ['git', 'add', '-A', '--', '.', ':!graphify-out'],
          ['git', 'commit', '-q', '-m', 'Chiasmes: etudes ajoutees (ChatGPT) via ajouter.py\n\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>'],
          ['git', 'push', '-q']):
    sp.run(c, check=True)
print('pousse :', sp.run(['git', 'log', '--oneline', '-1'], capture_output=True, text=True).stdout.strip())
