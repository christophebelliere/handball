#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Suivi des matchs de plusieurs equipes d'un club (handball).

Principe :
  1. handapi.fr  -> decouverte du club, des equipes et de leurs poules (aucun ID en dur)
  2. ffhandball.fr -> lecture des pages poule + journee (donnees officielles, matchs joues
     ET matchs a venir)

Sortie :
  - affichage console : matchs joues / a venir par equipe
  - suivi_handball.csv : export complet
  - .suivi_handball_etat.json : etat precedent, pour signaler nouveaux matchs et
    nouveaux scores a chaque execution
"""

import csv
import io
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# ------------------------------------------------------------------ config

# Equipes suivies. La selection se fait sur le NOM DE LA COMPETITION
# (categorie + sexe), pas sur un identifiant.
#
# « equipes » (optionnel) restreint le suivi a des noms d'equipe precis quand
# un club engage plusieurs equipes dans la meme categorie : le nom change
# parfois d'une phase a l'autre (« .../BELBEUF » devient « .../BELBEUF 1 » en
# phase 2), d'ou la liste des libelles connus.
EQUIPES_SUIVIES = [
    # FFHB affiche desormais les deux equipes -13 sous le meme libelle en
    # phase 2 (« E BONSECOURS/BELBEUF (-13M DEP) ») : le niveau de la phase
    # (EXCELLENCE pour l'equipe 1, HONNEUR pour l'equipe 2) les distingue.
    {"club": "Bonsecours", "categorie": "-13", "sexe": "M", "libelle": "U13M Bonsecours",
     "equipes": ["E BONSECOURS/BELBEUF", "E BONSECOURS/BELBEUF 1"],
     "equipes_poules": ["E BONSECOURS/BELBEUF", "E BONSECOURS/BELBEUF 1",
                        "E BONSECOURS/BELBEUF (-13M DEP)"],
     "phase_filtre": "EXCELLENCE"},
    {"club": "Bonsecours", "categorie": "-13", "sexe": "M", "libelle": "U13M2 Bonsecours",
     "equipes": ["E BONSECOURS/BELBEUF 2"],
     "equipes_poules": ["E BONSECOURS/BELBEUF 2", "E BONSECOURS/BELBEUF (-13M DEP)"],
     "phase_filtre": "HONNEUR", "sans_coupe": True},
    {"club": "Bonsecours", "categorie": "-15", "sexe": "M", "libelle": "U15M Bonsecours"},
    {"club": "Belbeuf", "categorie": "+16", "sexe": "F", "libelle": "SeniorF Belbeuf"},
    # Equipe 1 seniors masculins (Honneur regional). Les coupes sont finies
    # pour eux (elimines) : « sans_coupe » evite de les afficher.
    {"club": "Bonsecours", "categorie": "+16", "sexe": "M", "libelle": "SeniorM Bonsecours",
     "equipes": ["A.S.C. BONSECOURS"], "sans_coupe": True},
    # U11 : onglets dedies mais exclus de l'onglet Week-end (hors_weekend).
    {"club": "Bonsecours", "categorie": "-11", "sexe": "M", "libelle": "U11BO Bonsecours",
     "hors_weekend": True},
    {"club": "Belbeuf", "categorie": "-11", "sexe": "M", "libelle": "U11BE Belbeuf",
     "hors_weekend": True},
]

SAISON = "saison-2026-2027-22"
FFHB = "https://www.ffhandball.fr/competitions/" + SAISON
HANDAPI = "https://api.handapi.fr"

DOSSIER = os.path.dirname(os.path.abspath(__file__))

# Dossier des fichiers PUBLIES (page, calendrier, json, csv, logos). Par defaut
# le dossier du script ; SUIVI_SORTIE permet de les ecrire directement dans la
# racine web d'un hebergement, le code et l'etat restant hors du domaine public.
SORTIE = os.path.abspath(os.environ.get("SUIVI_SORTIE") or DOSSIER)

FICHIER_CSV = os.path.join(SORTIE, "suivi_handball.csv")
FICHIER_JSON = os.path.join(SORTIE, "matchs.json")
FICHIER_ICS = os.path.join(SORTIE, "calendrier.ics")
FICHIER_HTML = os.path.join(SORTIE, "index.html")
FICHIER_ETAT = os.path.join(DOSSIER, ".suivi_handball_etat.json")
# Sauvegarde des decouvertes handapi (club, equipes, poules, phases) : permet
# de continuer a collecter sur ffhandball.fr quand handapi est indisponible.
# Versionnee comme l'etat de suivi.
FICHIER_SAUVEGARDE = os.path.join(DOSSIER, ".handapi_sauvegarde.json")
FICHIER_INDEX = os.path.join(DOSSIER, "ffhb_poules_index.json")
DOSSIER_LOGOS = os.path.join(SORTIE, "logos")

MAX_JOURNEES = 40
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


# ------------------------------------------------------------------ utils

def sans_accents(t):
    t = unicodedata.normalize("NFD", t or "")
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def slugifier(t):
    t = sans_accents(t).lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def http_get(url, timeout=30):
    req = Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json"})
    with urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def http_get_safe(url, timeout=30):
    try:
        return http_get(url, timeout)
    except HTTPError as e:
        return None if e.code == 404 else None
    except (URLError, OSError):
        return None


def http_get_bytes(url, timeout=30):
    req = Request(url, headers={"User-Agent": UA})
    with urlopen(req, timeout=timeout) as r:
        return r.read()


LOGOS = {}


def logo_local(fichier, taille=128):
    """Telecharge le logo FFHB dans logos/ (cache disque) et renvoie son chemin relatif.

    FFHB publie les logos sous la forme media-logos-clubs.ffhandball.fr/{taille}/{base}.webp
    ou {base} est le nom de fichier d'origine prive de son extension.
    """
    if not fichier:
        return None
    if fichier in LOGOS:
        return LOGOS[fichier]

    base = os.path.splitext(os.path.basename(str(fichier)))[0]
    nom = base + ".webp"
    chemin = os.path.join(DOSSIER_LOGOS, nom)
    rel = "logos/" + nom

    ok = os.path.exists(chemin) and os.path.getsize(chemin) > 0
    if not ok:
        try:
            data = http_get_bytes(f"https://media-logos-clubs.ffhandball.fr/{taille}/{base}.webp")
            os.makedirs(DOSSIER_LOGOS, exist_ok=True)
            with open(chemin, "wb") as f:
                f.write(data)
            ok = len(data) > 0
        except Exception:
            ok = False

    LOGOS[fichier] = rel if ok else None
    return LOGOS[fichier]


_HANDAPI_HS = False


def handapi(path, essais=3):
    """Appel handapi avec reprise : le service peut etre lent ou indisponible
    quelques secondes, un delai depasse ne doit pas faire echouer la collecte."""
    global _HANDAPI_HS
    if _HANDAPI_HS:
        raise URLError("handapi indisponible (deja en echec sur cette collecte)")
    derniere = None
    for essai in range(essais):
        try:
            return json.loads(http_get(HANDAPI + path, timeout=25))
        except HTTPError as e:
            # Une 404 (ressource absente) est une vraie reponse : inutile de reessayer.
            if 400 <= e.code < 500:
                raise
            derniere = e
        except Exception as e:
            derniere = e
        if essai + 1 < essais:
            time.sleep(3 * (essai + 1))
    # Inutile de refaire patienter chaque cible : les suivantes passeront
    # directement par la sauvegarde.
    _HANDAPI_HS = True
    raise derniere


_SAUVEGARDE = None
_sauvegarde_modifiee = False


def charger_sauvegarde():
    """Charge la sauvegarde des decouvertes handapi (poules, equipes, logo)."""
    global _SAUVEGARDE
    if _SAUVEGARDE is None:
        try:
            with open(FICHIER_SAUVEGARDE, encoding="utf-8") as f:
                _SAUVEGARDE = json.load(f)
        except Exception:
            _SAUVEGARDE = {}
        if not isinstance(_SAUVEGARDE, dict):
            _SAUVEGARDE = {}
        if not isinstance(_SAUVEGARDE.get("cibles"), dict):
            _SAUVEGARDE["cibles"] = {}
    return _SAUVEGARDE


def enregistrer_sauvegarde(cible, logo, equipes_retenues, poules):
    """Met a jour la sauvegarde d'une cible apres une decouverte handapi reussie."""
    global _sauvegarde_modifiee
    sv = charger_sauvegarde()
    entree = {
        "logo": logo,
        "equipes": sorted(set(equipes_retenues or [])),
        "poules": [
            {
                "poule_id": str(p["poule_id"]),
                "poule_nom": p.get("poule_nom"),
                "phase": p.get("phase"),
                "phase_id": str(p.get("phase_id") or ""),
                "competition": {
                    "id_ffhb": str((p.get("competition") or {}).get("id_ffhb") or ""),
                    "nom": (p.get("competition") or {}).get("nom"),
                    "niveau": (p.get("competition") or {}).get("niveau"),
                },
            }
            for p in poules
        ],
    }
    if sv["cibles"].get(cible["libelle"]) != entree:
        sv["cibles"][cible["libelle"]] = entree
        sv["maj"] = datetime.now().astimezone().isoformat(timespec="seconds")
        _sauvegarde_modifiee = True


def sauver_sauvegarde():
    """Ecrit la sauvegarde sur disque si elle a change (fichier versionne)."""
    global _sauvegarde_modifiee
    if _SAUVEGARDE is None or not _sauvegarde_modifiee:
        return
    try:
        tmp = FICHIER_SAUVEGARDE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_SAUVEGARDE, f, ensure_ascii=False, indent=1)
        os.replace(tmp, FICHIER_SAUVEGARDE)
        _sauvegarde_modifiee = False
    except Exception as e:
        print(f"  sauvegarde handapi non ecrite : {e}")


# ------------------------------------------------------------------ ffhb

SMARTFIRE = re.compile(r"<smartfire-component name='([^']+)' attributes=\"([^\"]*)\"", re.DOTALL)


def composants(html):
    out = []
    for m in SMARTFIRE.finditer(html):
        b = m.group(2)
        for a, c in (("&quot;", '"'), ("&#39;", "'"), ("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&")):
            b = b.replace(a, c)
        try:
            out.append((m.group(1), json.loads(b)))
        except Exception:
            continue
    return out


def composant(html, nom):
    for n, a in composants(html):
        if n == nom:
            return a
    return None


def rencontres_de(html):
    a = composant(html, "competitions---rencontre-list")
    return (a or {}).get("rencontres") or []


def url_fdm(code, variante=0):
    """Adresse du PDF de la feuille de match electronique (code de 7 caracteres).

    variante (1 a 127) encode differemment quelques caracteres du nom
    (W%41GYUIX.pdf) : CloudFront indexe son cache sur l adresse brute, donc
    cette cle differente contourne le cache de 24 h et sert la version a jour
    (ou un 404 frais quand la feuille n est pas encore en ligne). variante=0
    laisse l adresse officielle intacte.
    """
    code = str(code or "").strip()
    if len(code) != 7:
        return None
    nom = ""
    for i, c in enumerate(code):
        if variante and (variante >> i) & 1:
            nom += "%%%02X" % ord(c)
        else:
            nom += c
    return "https://fdm.fdme.ffhandball.fr/" + "/".join(code[:4]) + f"/{nom}.pdf"


def variante_fraiche():
    """Variante de 1 a 127 qui change a chaque tranche de 20 minutes."""
    return int(time.time() // 1200) % 127 + 1


def feuille_pdf(m, timeout=25):
    """Telecharge la feuille de match si elle est en ligne.

    FFHB genere la feuille des que la table la saisit, sans attendre la
    validation du score : c est elle qu on peut ouvrir le soir du match, alors
    que la page de la competition affiche encore « a jouer ». Les rencontres a
    venir repondent 404. Renvoie (adresse verifiee, octets du PDF) ou
    (None, None).
    """
    url = url_fdm(m.get("fdm"), variante_fraiche())
    if not url:
        return None, None
    try:
        req = Request(url, headers={"User-Agent": UA})
        with urlopen(req, timeout=timeout) as r:
            if not (200 <= r.status < 300):
                return None, None
            data = r.read()
    except Exception:
        return None, None
    if not data.startswith(b"%PDF"):
        return None, None
    return url, data


_LECTEUR_PDF = None


def _lecteur_pdf():
    """PdfReader de pypdf, ou None si la bibliotheque n est pas installee."""
    global _LECTEUR_PDF
    if _LECTEUR_PDF is None:
        try:
            from pypdf import PdfReader
            _LECTEUR_PDF = PdfReader
        except Exception:
            _LECTEUR_PDF = False
    return _LECTEUR_PDF or None


def _nom_comparable(t):
    """Nom d equipe reduit aux lettres et chiffres (la feuille ecrit parfois
    « AUFFAY -TOTES » la ou la competition affiche « AUFFAY-TOTES »)."""
    t = sans_accents(str(t or "")).upper()
    for a, b in (("Œ", "OE"), ("Æ", "AE"), ("ß", "SS")):
        t = t.replace(a, b)
    return re.sub(r"[^A-Z0-9]", "", t)


def score_feuille(data, m):
    """Score final lu sur la premiere page de la feuille de match (PDF).

    La feuille est chiffree AES sans mot de passe utilisateur (impression et
    extraction autorisees) : pypdf la dechiffre avec un mot de passe vide. La
    ligne cherchee est celle de l en-tete, « DOMICILE / EXTERIEUR 15 20 ».
    Les noms des deux equipes sont verifies pour ne jamais attribuer le score
    d une autre rencontre. Renvoie {"dom": 15, "ext": 20} ou None.
    """
    PdfReader = _lecteur_pdf()
    if not PdfReader:
        return None
    try:
        lecteur = PdfReader(io.BytesIO(data))
        if lecteur.is_encrypted:
            lecteur.decrypt("")
        if not lecteur.pages:
            return None
        texte = lecteur.pages[0].extract_text() or ""
    except Exception:
        return None
    attendu = (_nom_comparable(m.get("domicile")),
               _nom_comparable(m.get("exterieur")))
    for ligne in texte.splitlines():
        ligne = re.sub(r"\s+", " ", ligne).strip()
        mm = re.match(r"^(.+?) / (.+?) (\d{1,3}) (\d{1,3})$", ligne)
        if not mm:
            continue
        dom, ext = _nom_comparable(mm.group(1)), _nom_comparable(mm.group(2))
        sd, se = int(mm.group(3)), int(mm.group(4))
        if (dom, ext) != attendu or sd > 150 or se > 150:
            continue
        return {"dom": sd, "ext": se}
    return None


def aujourdhui_paris():
    """Date du jour en heure de Paris (le runner et le Mac sont en UTC)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()
    except Exception:
        return datetime.now().date().isoformat()


def equipes_de(html):
    a = composant(html, "competitions---poule-selector")
    if not a:
        return {}
    eqs = a.get("equipes") or a.get("equipe_options") or []
    return {e.get("id"): e.get("libelle") for e in eqs}


def classement_de(html):
    """Classement officiel publie par la poule (vide pour les coupes sans classement)."""
    a = composant(html, "competitions---mini-classement-or-ads")
    if not a:
        return []
    lignes = []
    for c in a.get("classements") or []:
        lignes.append({
            "place": c.get("place"),
            "equipe": c.get("equipe_libelle"),
            "points": c.get("point"),
            "joues": c.get("joue"),
            "gagnes": c.get("gagne"),
            "nuls": c.get("nul"),
            "perdus": c.get("perdu"),
            "buts_pour": c.get("butPlus"),
            "buts_contre": c.get("butMoins"),
            "difference": c.get("diff"),
            "structure_id": c.get("ext_structureId"),
            "logo": c.get("structure_logo") or None,
        })
    return lignes


def poule_id_de(html):
    a = composant(html, "competitions---journee-selector")
    if a:
        return str(a.get("ext_poule_id") or "")
    r = rencontres_de(html)
    if r:
        return str(r[0].get("extPouleId") or "")
    return ""


def numeros_journees(html):
    """Liste des journees declarees par la poule (evite les 404)."""
    a = composant(html, "competitions---journee-selector")
    if not a:
        return []
    brut = (a.get("poule") or {}).get("journees")
    if not brut:
        return []
    try:
        liste = json.loads(brut) if isinstance(brut, str) else brut
    except Exception:
        return []
    nums = []
    for j in liste:
        try:
            nums.append(int(j.get("journee_numero")))
        except (TypeError, ValueError):
            continue
    return sorted(set(nums))


def dates_journees(html):
    """Date de debut de chaque journee (« samedi 9 janvier » du week-end prevu).

    FFHB ne renseigne pas toujours la date de chaque rencontre (tournois,
    journees pas encore horodatees) mais publie la fenetre de la journee
    (date_debut / date_fin). Cette date sert de repli pour classer le match
    dans le bon week-end.
    """
    a = composant(html, "competitions---journee-selector")
    if not a:
        return {}
    brut = (a.get("poule") or {}).get("journees")
    if not brut:
        return {}
    try:
        liste = json.loads(brut) if isinstance(brut, str) else brut
    except Exception:
        return {}
    out = {}
    for j in liste:
        try:
            num = int(j.get("journee_numero"))
        except (TypeError, ValueError):
            continue
        d = (j.get("date_debut") or "")[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", d):
            out[num] = d
    return out


# ------------------------------------------------------------------ resolution des URLs

_index_cache = None


def charger_index():
    """Cache local poule_id -> URL (issu des sitemaps FFHB)."""
    global _index_cache
    if _index_cache is not None:
        return _index_cache
    if os.path.exists(FICHIER_INDEX):
        try:
            with open(FICHIER_INDEX, encoding="utf-8") as f:
                _index_cache = json.load(f)
                return _index_cache
        except Exception:
            pass
    _index_cache = {}
    return _index_cache


def construire_index(progress=None):
    """Telecharge l'index officiel des poules (sitemaps). Operation lourde, mise en cache."""
    global _index_cache
    print("  construction de l'index des poules FFHB (une seule fois, ~1 min)...")
    racine = http_get_safe("https://www.ffhandball.fr/sitemap_index.xml")
    if not racine:
        return {}
    sitemaps = re.findall(r"<loc>([^<]*competitions_poules-sitemap[^<]*)</loc>", racine)
    mapping = {}
    for i, sm in enumerate(sitemaps, 1):
        body = http_get_safe(sm, timeout=45) or ""
        for loc in re.findall(r"<loc>([^<]*)</loc>", body):
            m = re.search(r"/poule-(\d+)/?$", loc)
            if m:
                pid = m.group(1)
                if pid not in mapping or SAISON in loc:
                    mapping[pid] = loc
        if progress and i % 20 == 0:
            progress(i, len(sitemaps), len(mapping))
    _index_cache = mapping
    try:
        with open(FICHIER_INDEX, "w", encoding="utf-8") as f:
            json.dump(mapping, f)
    except Exception:
        pass
    return mapping


def resoudre_poule(poule_id, competition):
    """Retourne (url, html) de la page poule."""
    nom = competition.get("nom") or ""
    niveau = competition.get("niveau") or "departemental"
    cid = competition.get("id_ffhb") or ""
    slug = f"{slugifier(nom)}-{cid}"

    types = list(dict.fromkeys([niveau, "coupe-de-france"]))
    for typ in types:
        url = f"{FFHB}/{typ}/{slug}/poule-{poule_id}/"
        html = http_get_safe(url)
        if html and poule_id_de(html) == str(poule_id):
            return url, html

    # repli : index sitemaps (desactive par defaut : ~16 Mo sur disque)
    if os.environ.get("SUIVI_INDEX") != "1":
        return None, None

    index = charger_index()
    url = index.get(str(poule_id))
    if url:
        html = http_get_safe(url)
        if html and poule_id_de(html) == str(poule_id):
            return url, html

    index = construire_index(lambda i, n, c: print(f"    {i}/{n} sitemaps, {c} poules"))
    url = index.get(str(poule_id))
    if url:
        html = http_get_safe(url)
        if html and poule_id_de(html) == str(poule_id):
            return url, html
    return None, None


# ------------------------------------------------------------------ decoding des competitions

CATEGORIE_RE = re.compile(r"^\s*([+-])\s*(\d{1,2})\b")


def categorie_de(nom):
    m = CATEGORIE_RE.match(nom or "")
    if not m:
        return None
    return f"{m.group(1)}{int(m.group(2))}"


def sexe_de(nom):
    n = sans_accents(nom or "").upper()
    if "FEMININ" in n:
        return "F"
    if "MASCULIN" in n:
        return "M"
    return None


def competition_correspond(competition, cible):
    nom = competition.get("nom") or ""
    if cible.get("sans_coupe") and "COUPE" in sans_accents(nom).upper():
        return False
    cat = categorie_de(nom)
    sexe = sexe_de(nom)

    attendu_cat = cible["categorie"]
    attendu_sexe = cible["sexe"]

    if sexe is not None and sexe != attendu_sexe:
        return False
    if attendu_sexe == "F" and sexe is None:
        return False

    if attendu_cat.startswith("+"):
        # senior : categorie +16 explicite, ou absence de categorie (coupes nationales)
        return cat is None or cat == attendu_cat
    return cat == attendu_cat


# ------------------------------------------------------------------ decouverte

def trouver_club(nom):
    cibles = handapi("/v1/clubs?q=" + nom.replace(" ", "+")).get("data", [])
    if not cibles:
        return None
    exact = [c for c in cibles if sans_accents(c.get("nom", "")).lower().find(sans_accents(nom).lower()) >= 0]
    pool = exact or cibles
    for c in pool:
        if c.get("ville") and sans_accents(c["ville"]).lower() == sans_accents(nom).lower():
            return c
    return pool[0]


def equipes_du_club(club_id):
    return handapi(f"/v1/clubs/{club_id}/equipes").get("data", [])


def poules_de_lequipe(equipe, cible):
    """Poules ou cette equipe est engagee, dans les competitions correspondant a la cible."""
    out = []
    for eng in equipe.get("engagements", []):
        comp = eng.get("competition") or {}
        poule = eng.get("poule") or {}
        if not competition_correspond(comp, cible):
            continue
        if not poule.get("id_ffhb"):
            continue
        out.append({
            "poule_id": str(poule["id_ffhb"]),
            "poule_nom": poule.get("nom"),
            "phase": (eng.get("phase") or {}).get("nom"),
            "phase_id": str((eng.get("phase") or {}).get("id_ffhb") or ""),
            "competition": comp,
        })
    return out


_COMPETITIONS = {}


def fiche_competition(competition_id):
    """Fiche handapi d'une competition (phases et poules), mise en cache."""
    cid = str(competition_id)
    if cid not in _COMPETITIONS:
        _COMPETITIONS[cid] = handapi(f"/v1/competitions/{cid}").get("data") or {}
    return _COMPETITIONS[cid]


def _numero_phase(nom):
    """Numero d'une phase de championnat (« ... - PHASE 2 - EXCELLENCE » -> 2)."""
    m = re.search(r"\bPHASE\s+(\d+)\b", sans_accents(nom or "").upper())
    return int(m.group(1)) if m else None


def _poule_contient(html_poule, attendu):
    """Vrai si l'equipe suivie figure dans la poule (liste des equipes ou rencontres).

    attendu est soit une etiquette de club (sous-chaine, cas general), soit la
    liste des noms d'equipe exacts quand plusieurs equipes du club sont suivies
    separement (U13M et U13M2 par exemple).
    """
    noms = list(equipes_de(html_poule).values())
    for r in rencontres_de(html_poule):
        noms += [r.get("equipe1Libelle") or "", r.get("equipe2Libelle") or ""]
    if isinstance(attendu, (list, tuple, set)):
        voulus = {_nom_comparable(x) for x in attendu}
        return any(_nom_comparable(n) in voulus for n in noms)
    return attendu in sans_accents(" ".join(noms)).upper()


def poules_de_competition(competition, phases_connues=(), poules_connues=(), attendu="",
                          filtre_phase=""):
    """Poules des phases publiees apres les engagements de handapi.

    Les engagements renvoyes par handapi ne decrivent que la phase en cours :
    quand la federation publie le tour suivant d'une coupe ou la phase 2 d'un
    championnat, sa poule n'apparait nulle part dans les engagements. On lit
    donc la fiche de la competition. Les poules deja connues ont les plus
    petits identifiants (numerotation sequentielle cote FFHB) : toute phase
    contenant une poule plus recente est nouvelle. Pour un championnat, une
    nouvelle phase compte plusieurs poules (Excellence, Honneur, ...) et une
    seule est la notre : on verifie la composition de chaque poule et on ne
    garde que celle ou figure l'equipe suivie. Le nom d'equipe peut changer
    d'une phase a l'autre (suffixe « 1 »), d'ou le test sur l'etiquette du club.
    """
    if not attendu:
        return []
    phases = fiche_competition(competition.get("id_ffhb")).get("phases") or []
    if filtre_phase:
        # Filtre de niveau (EXCELLENCE / HONNEUR) pour departager deux equipes
        # qui portent le meme libelle ; sans phase correspondante (coupe), on
        # garde toutes les phases de la competition.
        mot = sans_accents(filtre_phase).upper()
        filtrees = [ph for ph in phases
                    if mot in sans_accents(ph.get("nom") or "").upper()]
        if filtrees:
            phases = filtrees

    connues = {str(p) for p in phases_connues}
    ids = []
    for pid in poules_connues:
        try:
            ids.append(int(pid))
        except (TypeError, ValueError):
            pass
    if not ids:
        return []
    seuil = max(ids)

    candidates = []
    for ph in phases:
        if str(ph.get("id_ffhb")) in connues:
            continue
        poules = [q for q in (ph.get("poules") or [])
                  if str(q.get("id_ffhb") or "").isdigit()]
        if not any(int(q["id_ffhb"]) > seuil for q in poules):
            continue
        candidates.append((ph, poules))

    # « PHASE 2 - EXCELLENCE » et « PHASE 2 - HONNEUR » sont deux phases du
    # meme tour : l'equipe n'est engagee que dans une seule. On regroupe les
    # phases par numero pour ne pas parcourir inutilement tout le tour.
    groupes = {}
    for ph, poules in candidates:
        num = _numero_phase(ph.get("nom"))
        cle = ("phase", num) if num is not None else ("phase", str(ph.get("id_ffhb")))
        groupes.setdefault(cle, []).append((ph, poules))

    out = []
    for lot in groupes.values():
        trouve = False
        for ph, poules in lot:
            if trouve:
                break
            for q in poules:
                pid = str(q["id_ffhb"])
                url, html = resoudre_poule(pid, competition)
                if not html or not _poule_contient(html, attendu):
                    continue
                out.append({
                    "poule_id": pid,
                    "poule_nom": q.get("nom"),
                    "phase": ph.get("nom"),
                    "phase_id": str(ph.get("id_ffhb") or ""),
                    "competition": competition,
                    "_deja": (url, html),
                })
                trouve = True
                break
    return out


# ------------------------------------------------------------------ scraping

def scraper_poule(poule_id, competition, etiquette, verbose=True, deja=None):
    if deja:
        url, html_poule = deja
    else:
        url, html_poule = resoudre_poule(poule_id, competition)
    if not html_poule:
        if verbose:
            print(f"    poule {poule_id} introuvable (URL non resolue)")
        return {"matchs": [], "classement": []}

    equipes = equipes_de(html_poule)
    dates_j = dates_journees(html_poule)
    nums = numeros_journees(html_poule)
    if not nums:
        nums = list(range(1, MAX_JOURNEES + 1))

    def garder(r):
        n1 = r.get("equipe1Libelle") or equipes.get(r.get("equipe1Id")) or ""
        n2 = r.get("equipe2Libelle") or equipes.get(r.get("equipe2Id")) or ""
        return etiquette in sans_accents(n1 + " " + n2).upper()

    trouves = {}
    nos_libelles = set()

    def ajouter(r):
        rid = str(r.get("ext_rencontreId") or r.get("id"))
        n1 = r.get("equipe1Libelle") or equipes.get(r.get("equipe1Id")) or "?"
        n2 = r.get("equipe2Libelle") or equipes.get(r.get("equipe2Id")) or "?"
        for n in (n1, n2):
            if etiquette in sans_accents(n).upper():
                nos_libelles.add(n)
        s1, s2 = r.get("equipe1Score"), r.get("equipe2Score")
        renseigne = s1 not in (None, "") and s2 not in (None, "")
        numerique = str(s1).isdigit() and str(s2).isdigit()
        joue = renseigne
        journee = str(r.get("journeeNumero") or "")
        date = (r.get("date") or "")[:10]
        if not date:
            # Date de la rencontre non publiee : repli sur le week-end prevu
            # pour la journee (la rencontre reste sans heure).
            try:
                date = dates_j.get(int(journee), "")
            except (TypeError, ValueError):
                date = ""
        trouves[rid] = {
            "id": rid,
            "date": date,
            "heure": (r.get("date") or "")[11:16],
            "journee": journee,
            "domicile": n1,
            "exterieur": n2,
            "score_dom": s1 if joue else None,
            "score_ext": s2 if joue else None,
            "joue": joue,
            "score_valide": numerique,
            "competition": competition.get("nom"),
            "poule_id": poule_id,
            "poule": None,
            "url": url,
            # Code de la feuille de match electronique : sert a composer l URL
            # du PDF officiel (fdm.fdme.ffhandball.fr). Peut manquer.
            "fdm": r.get("fdmCode") or None,
            "logo_dom": r.get("structure1Logo") or None,
            "logo_ext": r.get("structure2Logo") or None,
        }

    for r in rencontres_de(html_poule):
        if garder(r):
            ajouter(r)

    lues, vides = 0, 0
    for j in nums:
        html_j = http_get_safe(url.rstrip("/") + f"/journee-{j}/")
        if not html_j:
            continue
        lues += 1
        ren = rencontres_de(html_j)
        if not ren:
            vides += 1
            if vides >= 2:
                break
            continue
        vides = 0
        for r in ren:
            if garder(r):
                ajouter(r)

    if verbose:
        print(f"    poule {poule_id} : {len(trouves)} match(s) ({lues} journee(s) lues)")
    return {
        "matchs": list(trouves.values()),
        "classement": classement_de(html_poule),
        "nos_equipes": sorted(nos_libelles),
        "url": url,
    }


def _decouvrir_cible(cible, etiquette):
    """Interroge handapi : club, equipes, engagements, phases -> poules a lire."""
    club = trouver_club(cible["club"])
    if not club:
        raise RuntimeError(f"club {cible['club']} introuvable sur handapi")
    cid = club.get("id_ffhb")
    if not club.get("logo_club"):
        club = {**club, **(handapi(f"/v1/clubs/{cid}").get("data") or {})}
    logo = club.get("logo_club")
    print(f"  club : {club.get('nom')} (id_ffhb={cid})")

    equipes = equipes_du_club(cid)
    poules, vus = [], set()
    equipes_retenues = []
    competitions = {}  # id_ffhb -> competition vue dans les engagements
    noms_cibles = {_nom_comparable(x) for x in (cible.get("equipes") or [])}
    # critere de presence en poule : noms exacts si le suivi porte sur une
    # equipe precise, sinon l'etiquette du club
    attendu = cible.get("equipes_poules") or cible.get("equipes") or etiquette

    def retenir(p):
        if p["poule_id"] in vus:
            return False
        vus.add(p["poule_id"])
        poules.append(p)
        return True

    def noter(cle, comp, p=None):
        competitions.setdefault(cle, {"competition": comp, "phases": set(),
                                      "poules": set()})
        if p:
            if p.get("phase_id"):
                competitions[cle]["phases"].add(p["phase_id"])
            competitions[cle]["poules"].add(p["poule_id"])

    # equipes du club qui portent ce suivi (toutes par defaut)
    retenues = [eq for eq in equipes
                if not noms_cibles or _nom_comparable(eq.get("nom")) in noms_cibles]

    for eq in retenues:
        ps = poules_de_lequipe(eq, cible)
        if not ps:
            continue
        equipes_retenues.append(eq.get("nom"))
        for p in ps:
            retenir(p)
            noter(str(p["competition"].get("id_ffhb")), p["competition"], p)

    # Une equipe engagee en cours de saison (2e equipe) n'est pas encore
    # listee par handapi : les engagements des equipes soeurs du club
    # donnent seulement les phases/poules de reference, sans etre ramenes
    # dans ce suivi ; ensuite la fiche de la competition et le contenu de
    # chaque poule localisent la sienne.
    if noms_cibles:
        for eq in equipes:
            for p in poules_de_lequipe(eq, cible):
                noter(str(p["competition"].get("id_ffhb")), p["competition"], p)

    # phases publiees apres les engagements (tours suivants de coupe, phase 2
    # d'un championnat) : la poule n'est pas encore listee dans les engagements
    for info in competitions.values():
        for p in poules_de_competition(info["competition"], info["phases"],
                                       info["poules"], attendu,
                                       cible.get("phase_filtre") or ""):
            if retenir(p):
                print(f"    + {p['phase']} / {p['poule_nom']}"
                      f" (poule {p['poule_id']})")

    return logo, equipes_retenues, poules


def collecter():
    resultat = []
    for cible in EQUIPES_SUIVIES:
        print(f"\n=== {cible['libelle']} ===")
        # etiquette de filtrage : le nom d'equipe FFHB contient en general le nom du club
        etiquette = sans_accents(cible["club"]).upper()
        try:
            logo, equipes_retenues, poules = _decouvrir_cible(cible, etiquette)
        except Exception as erreur:
            # handapi indisponible : on reprend la derniere decouverte connue
            # (poules, equipes, logo) et on continue a lire ffhandball.fr.
            sv = charger_sauvegarde()["cibles"].get(cible["libelle"])
            if not sv or not sv.get("poules"):
                raise
            print(f"  handapi indisponible ({erreur}) : sauvegarde utilisee "
                  f"({len(sv['poules'])} poules)")
            logo = sv.get("logo")
            equipes_retenues = list(sv.get("equipes") or [])
            poules = [
                {
                    "poule_id": str(p["poule_id"]),
                    "poule_nom": p.get("poule_nom"),
                    "phase": p.get("phase"),
                    "phase_id": p.get("phase_id") or "",
                    "competition": p.get("competition") or {},
                }
                for p in sv["poules"]
            ]
        else:
            if poules:
                enregistrer_sauvegarde(cible, logo, equipes_retenues, poules)

        cible["_logo"] = logo
        if not poules:
            print("  aucune poule correspondante")
            continue

        print(f"  equipes : {', '.join(sorted(set(equipes_retenues)))}")
        print(f"  {len(poules)} poule(s) :")
        for p in poules:
            print(f"    - {p['competition'].get('nom')} / {p['poule_nom']} (poule {p['poule_id']})")

        for p in poules:
            res = scraper_poule(p["poule_id"], p["competition"], etiquette,
                                deja=p.get("_deja"))
            cible.setdefault("_classements", [])
            if res["classement"]:
                cible["_classements"].append({
                    "competition": p["competition"].get("nom"),
                    "phase": p.get("phase"),
                    "poule": p["poule_nom"],
                    "poule_id": p["poule_id"],
                    "url": res["url"],
                    "nos_equipes": res.get("nos_equipes", []),
                    "lignes": res["classement"],
                })
            for m in res["matchs"]:
                m["equipe"] = cible["libelle"]
                m["poule"] = p["poule_nom"]
                m["phase"] = p.get("phase")
                resultat.append(m)

    # deduplication globale
    vus, uniques = set(), []
    for m in resultat:
        cle = (m["equipe"], m["id"])
        if cle in vus:
            continue
        vus.add(cle)
        uniques.append(m)

    # Feuille de match : FFHB la met en ligne des la saisie de la table, bien
    # avant de publier le score sur la page de la competition. Pour les
    # rencontres deja jouees dans les faits mais encore sans score officiel, on
    # verifie qu elle existe vraiment (le lien ne doit apparaitre que s il mene
    # quelque part) et on lit son score, affiche en attendant la validation
    # (les rencontres a venir n ont pas de feuille).
    jour = aujourdhui_paris()
    for m in uniques:
        m["fdm_dispo"] = False
        m["fdm_url"] = None
        m["score_provisoire"] = None
        if m.get("joue") or not m.get("date") or m["date"] > jour:
            continue
        url, pdf = feuille_pdf(m)
        if not url:
            continue
        m["fdm_dispo"] = True
        m["fdm_url"] = url
        provisoire = score_feuille(pdf, m)
        if provisoire:
            m["score_provisoire"] = provisoire
            print(f"    feuille {m.get('fdm')} : score provisoire "
                  f"{provisoire['dom']}-{provisoire['ext']} "
                  f"({m['domicile']} / {m['exterieur']})")

    return uniques


# ------------------------------------------------------------------ affichage / export

def tri(m):
    return (m.get("date") or "9999-99-99", m.get("heure") or "")


def quand(m):
    if not m.get("date"):
        return "date a definir      "
    return f"{m['date']} {m['heure'] or '    '}"


def resultat(m):
    """Score officiel, code FFHB (FO, PE, ...), ou score provisoire de la feuille."""
    if not m.get("joue"):
        sp = m.get("score_provisoire")
        if sp:
            return f"{sp['dom']}-{sp['ext']} (provisoire)"
        return "a jouer"
    return f"{m['score_dom']}-{m['score_ext']}"


def libelle_competition(m):
    comp = m.get("competition") or ""
    phase = (m.get("phase") or "").upper()
    if "PREPARATOIRE" in phase or "PREPA" in phase:
        return comp.replace("CHAMPIONNAT 76", "CHAMPIONNAT 76 / preparation").strip()
    return comp


def afficher(matchs):
    for cible in EQUIPES_SUIVIES:
        sel = sorted([m for m in matchs if m["equipe"] == cible["libelle"]], key=tri)
        joues = [m for m in sel if m["joue"]]
        avenir = [m for m in sel if not m["joue"]]

        print("\n" + "=" * 104)
        print(f"{cible['libelle'].upper()}  -  {len(joues)} joue(s), {len(avenir)} a venir")
        print("=" * 104)

        if not sel:
            print("  aucun match")
            continue

        print("  -- A VENIR --")
        if not avenir:
            print("     (aucun)")
        for m in avenir:
            suffixe = ""
            sp = m.get("score_provisoire")
            if sp:
                suffixe = f"  -> {sp['dom']}-{sp['ext']} (provisoire, feuille en ligne)"
            print(f"  {quand(m)}  J{m['journee']:<2}  {m['domicile']} / {m['exterieur']:<34} [{libelle_competition(m)}]{suffixe}")

        print("  -- JOUES --")
        if not joues:
            print("     (aucun)")
        for m in joues:
            suffixe = "" if m.get("score_valide") else "   <-- code FFHB, pas un score"
            print(f"  {quand(m)}  J{m['journee']:<2}  {m['domicile']} / {m['exterieur']:<34} {resultat(m):<8} [{libelle_competition(m)}]{suffixe}")


def exporter_csv(matchs):
    cols = ["equipe", "date", "heure", "journee", "domicile", "exterieur",
            "score_dom", "score_ext", "score_valide", "joue",
            "score_provisoire", "fdm", "fdm_dispo",
            "competition", "poule", "phase", "id", "url"]
    with open(FICHIER_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for m in sorted(matchs, key=lambda x: (x["equipe"], tri(x))):
            ligne = dict(m)
            sp = m.get("score_provisoire")
            ligne["score_provisoire"] = f"{sp['dom']}-{sp['ext']}" if sp else ""
            ligne["fdm_dispo"] = "oui" if m.get("fdm_dispo") else ""
            w.writerow(ligne)
    print(f"\nCSV  : {FICHIER_CSV}")


# ------------------------------------------------------------------ sorties web

def exporter_json(matchs):
    """Contrat de donnees consomme par la page web, le calendrier et les alertes."""
    equipes = []
    for cible in EQUIPES_SUIVIES:
        sel = sorted([m for m in matchs if m["equipe"] == cible["libelle"]], key=tri)
        equipes.append({
            "libelle": cible["libelle"],
            "club": cible["club"],
            "categorie": cible["categorie"],
            "sexe": cible["sexe"],
            "hors_weekend": bool(cible.get("hors_weekend")),
            "logo": logo_local(cible.get("_logo")),
            "matchs": [
                {
                    "id": m["id"],
                    "date": m["date"],
                    "heure": m["heure"],
                    "journee": m["journee"],
                    "domicile": m["domicile"],
                    "exterieur": m["exterieur"],
                    "score_dom": m["score_dom"],
                    "score_ext": m["score_ext"],
                    "joue": m["joue"],
                    "score_valide": m.get("score_valide", True),
                    "competition": m["competition"],
                    "phase": m.get("phase"),
                    "poule": m.get("poule"),
                    "url": m["url"],
                    "fdm": m.get("fdm"),
                    "fdm_dispo": bool(m.get("fdm_dispo")),
                    # Adresse verifiee (hors cache CloudFront) et score lu sur
                    # la feuille de match avant validation par la federation.
                    "fdm_url": m.get("fdm_url"),
                    "score_provisoire": m.get("score_provisoire"),
                    "logo_dom": logo_local(m.get("logo_dom")),
                    "logo_ext": logo_local(m.get("logo_ext")),
                }
                for m in sel
            ],
            "classements": [
                dict(cl, lignes=[dict(l, logo=logo_local(l.get("logo"))) for l in cl["lignes"]])
                for cl in cible.get("_classements", [])
            ],
        })

    data = {
        "genere_le": datetime.now().astimezone().isoformat(timespec="seconds"),
        "equipes": equipes,
    }
    with open(FICHIER_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"JSON : {FICHIER_JSON}")
    return data


def echapper_ics(t):
    return (str(t or "")
            .replace("\\", "\\\\")
            .replace(";", "\\;")
            .replace(",", "\\,")
            .replace("\n", "\\n"))


def exporter_ics(matchs):
    """Calendrier des matchs a venir, horaire inclus quand FFHB le publie."""
    from zoneinfo import ZoneInfo
    paris = ZoneInfo("Europe/Paris")

    def ligne_dt(m):
        d, h = m.get("date"), m.get("heure")
        if not d or not h:
            return None
        try:
            dt = datetime.strptime(f"{d} {h}", "%Y-%m-%d %H:%M").replace(tzinfo=paris)
        except ValueError:
            return None
        return dt.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")

    lignes = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Suivi Handball//FR",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Handball - Bonsecours / Belbeuf",
        "X-WR-TIMEZONE:Europe/Paris",
        "X-WR-CALDESC:Matchs officiels FFHandball - Bonsecours / Belbeuf",
        # demande aux clients de re-interroger le flux (RFC 7986 + Google/Outlook)
        "REFRESH-INTERVAL;VALUE=DURATION:PT3H",
        "X-PUBLISHED-TTL:PT3H",
    ]
    stamp = datetime.now(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")
    n = 0
    for m in sorted(matchs, key=tri):
        dt = ligne_dt(m)
        if not dt:
            continue
        n += 1
        lignes += [
            "BEGIN:VEVENT",
            f"UID:{m['id']}@suivi-handball",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{dt}",
            "DURATION:PT1H30M",
            f"SUMMARY:{echapper_ics(m['domicile'] + ' - ' + m['exterieur'])}",
            f"DESCRIPTION:{echapper_ics((m.get('competition') or '') + ' / ' + (m.get('equipe') or ''))}",
            f"CATEGORIES:{echapper_ics(m.get('equipe') or '')}",
            "END:VEVENT",
        ]
    lignes.append("END:VCALENDAR")

    # newline="" : sans cela, Python traduit chaque "\n" en "\r\n" et les
    # lignes finissent en "\r\r\n", ce que certains clients de calendrier
    # refusent (RFC 5545 exige exactement CRLF).
    with open(FICHIER_ICS, "w", encoding="utf-8", newline="") as f:
        f.write("\r\n".join(lignes) + "\r\n")
    print(f"ICS  : {FICHIER_ICS} ({n} evenement(s) date(s))")
    return n


def exporter_html(data):
    """Page autonome : aucun fichier externe, aucune execution serveur."""
    from vue_html import rendre_page

    page = rendre_page(data)
    with open(FICHIER_HTML, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"HTML : {FICHIER_HTML}")



def etat_et_alertes(matchs):
    ancien = {}
    if os.path.exists(FICHIER_ETAT):
        try:
            with open(FICHIER_ETAT, encoding="utf-8") as f:
                ancien = json.load(f)
        except Exception:
            ancien = {}

    nouveaux, maj = [], []
    for m in matchs:
        cle = f"{m['equipe']}|{m['id']}"
        memo = {"date": m["date"], "joue": m["joue"],
                "score_dom": m["score_dom"], "score_ext": m["score_ext"],
                "domicile": m["domicile"], "exterieur": m["exterieur"]}
        if cle not in ancien:
            nouveaux.append(m)
        else:
            a = ancien[cle]
            if (a.get("score_dom"), a.get("score_ext")) != (m["score_dom"], m["score_ext"]) and m["joue"]:
                maj.append(m)
        ancien[cle] = memo

    with open(FICHIER_ETAT, "w", encoding="utf-8") as f:
        json.dump(ancien, f, ensure_ascii=False, indent=1)

    print("\n" + "-" * 104)
    if nouveaux:
        print(f"NOUVEAU(X) MATCH(S) DEPUIS LA DERNIERE EXECUTION : {len(nouveaux)}")
        for m in sorted(nouveaux, key=tri):
            print(f"  + {m['equipe']:<22} {quand(m)}  {m['domicile']} / {m['exterieur']}  ({resultat(m)})")
    else:
        print("Aucun nouveau match depuis la derniere execution.")

    if maj:
        print(f"\nSCORE(S) MIS A JOUR : {len(maj)}")
        for m in sorted(maj, key=tri):
            print(f"  ~ {m['equipe']:<22} {quand(m)}  {m['domicile']} / {m['exterieur']}  -> {resultat(m)}")


def main():
    demarrer = datetime.now()
    os.makedirs(SORTIE, exist_ok=True)
    os.makedirs(DOSSIER_LOGOS, exist_ok=True)
    print("=" * 104)
    print(f"SUIVI HANDBALL - {demarrer:%d/%m/%Y %H:%M}")
    print("=" * 104)

    matchs = collecter()
    sauver_sauvegarde()

    # Garde-fou : si ffhandball.fr ne repond plus correctement, mieux vaut ne
    # rien ecrire du tout que publier une page vide qui ecraserait la bonne.
    minimum = int(os.environ.get("SUIVI_MIN_MATCHS", "10"))
    if len(matchs) < minimum:
        print(f"\nCollecte interrompue : {len(matchs)} match(s) seulement "
              f"(minimum {minimum}).")
        print("Aucun fichier n'a ete ecrit, la version precedente reste en ligne.")
        return 3

    afficher(matchs)
    exporter_csv(matchs)
    data = exporter_json(matchs)
    exporter_ics(matchs)
    exporter_html(data)
    etat_et_alertes(matchs)

    print(f"\nTermine en {(datetime.now() - demarrer).total_seconds():.1f}s - "
          f"{len(matchs)} match(s) suivi(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
