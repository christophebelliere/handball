# Suivi handball — Bonsecours / Belbeuf

Page web, flux calendrier `.ics` et classements pour sept équipes, alimentés
par les données officielles de [ffhandball.fr](https://www.ffhandball.fr). Les
U13M ont une 2e equipe (`U13M2 Bonsecours`), les seniors masculins ont leur
onglet (`SeniorM Bonsecours`, championnat Honneur régional) et les U11 de
Bonsecours (`U11BO`) et Belbeuf (`U11BE`) ont chacun le leur, hors onglet
Week-end.

- `index.html` — page autonome (onglet **Week-end**, puis une par équipe)
- `calendrier.ics` — flux à souscrire dans Outlook / Google / Apple
- `matchs.json` — données brutes
- `suivi_handball.csv` — export tableur
- `logos/` — logos des clubs, téléchargés depuis FFHandball
- `manifest.webmanifest` + `icones/` — installation sur l'écran d'accueil
  (iPhone / Android), sans cache local

## Fonctionnement

1. `handapi.fr` sert uniquement à découvrir les clubs, équipes, compétitions
   et poules (aucun identifiant n'est codé en dur). Chaque découverte réussie
   est sauvegardée dans `.handapi_sauvegarde.json` (versionné) : si handapi est
   indisponible, la collecte reprend cette sauvegarde et continue à lire
   ffhandball.fr.
2. Les matchs et les classements sont lus sur `ffhandball.fr`, seule source
   faisant foi pour les scores.
3. Les poules des tours de coupe à venir et des phases suivantes du
   championnat (phase 2 Excellence, Honneur...) sont retrouvées via la fiche de
   la compétition, car les engagements ne listent que la phase en cours ; seule
   la poule où figure l'équipe suivie est retenue.
4. La page, le calendrier, le JSON et le CSV sont réécrits, puis publiés.

### Score et feuille de match

FFHandball ne publie le score sur la page de la compétition qu'une fois la
feuille de match **validée** par la fédération — souvent le lundi. Le jour du
match, le score n'existe que dans la feuille électronique (PDF) que la table
saisit ; le site de la fédération l'affiche là, pas dans le classement.

La page suit donc trois moments distincts :

- **le lien « Feuille de match »** apparaît dès que le PDF existe en ligne
  (vérifié à chaque collecte, sur les rencontres passées ou du jour) : dans le
  programme du week-end et sur la case score/heure des onglets d'équipe ;
- **le score provisoire** est lu dans l'en-tête du PDF (première page) dès que
  la feuille est en ligne, et affiché avec la mention « provisoire » dans le
  week-end comme dans les résultats de l'équipe. La feuille est chiffrée par la
  fédération : `pypdf` et `cryptography` (voir `requirements.txt`, installés par
  le workflow) la déchiffrent sans mot de passe. L'adresse du PDF varie à chaque
  collecte (quelques caractères encodés) pour contourner le cache CloudFront de
  24 h et lire la dernière version ;
- **le score officiel** remplace le provisoire dès que FFHandball l'a publié sur
  la page de la compétition, et il est alors repris tel quel.

## Publication

Voir [`deploiement/README.md`](deploiement/README.md).

La collecte tourne dans GitHub Actions (`.github/workflows/collecte.yml`) et
publie sur **Cloudflare Pages**, servi par <https://handball.belliere.fr>. Si la
collecte est incomplète (site FFHandball ou handapi indisponible), rien n'est
publié et la version en ligne reste intacte. Les appels handapi sont réessayés
et une collecte interrompue par une panne réseau ne fait pas échouer le run :
la publication est simplement sautée jusqu'à la prochaine, sans mail d'échec.

Cadence : toutes les 3 h, plus un passage toutes les 30 min le samedi après-midi
quand une équipe joue. Le seul planificateur est le déclencheur Cloudflare, qui
part à l'heure dite là où les exécutions planifiées de GitHub sautent ou
arrivent en retard ; il n'y a plus de `schedule` côté GitHub. Un push de code
déclenche aussi une collecte pour publier tout de suite. Un garde-fou de
fraîcheur empêche les collectes en double. Aucune machine personnelle n'est
nécessaire.
