import json, math, os, re, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

SOURCE = "https://pepyto.taleez.com/api/careez"
ADRESSE = "92 rue Saint-Jacques, Nantes"
MAX_MIN = 70
CANDIDAT = os.environ.get("CANDIDAT", "Caz")
ETAT = Path("etat.json")
TOPIC = os.environ["NTFY_TOPIC"]
AGENT = "alerte-pepyto/1.0 (%s)" % os.environ.get("CONTACT", "usage personnel")

def get(url, **params):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def notifier(titre, message, lien):
    corps = json.dumps({"topic": TOPIC, "title": titre, "message": message, "click": lien}).encode()
    urllib.request.urlopen(urllib.request.Request("https://ntfy.sh/", data=corps), timeout=30)

def message_candidature(titre, ville):
    lieu = f" à {ville}" if ville else ""
    return (
        f"Bonjour,\n\n"
        f"Je vous contacte suite à votre annonce « {titre} »{lieu}. "
        f"Ce poste m'intéresse beaucoup et correspond tout à fait à mon profil et à mon expérience dans l'accompagnement.\n\n"
        f"Serait-il possible d'être mis en contact avec le bénéficiaire afin d'échanger plus en détail sur ses besoins et mes disponibilités ?\n\n"
        f"Cordialement,\n"
        f"{CANDIDAT}"
    )

def trouve(o, motif):
    """Première valeur simple dont la clé correspond, à n'importe quelle profondeur."""
    if isinstance(o, dict):
        for k, v in o.items():
            if v and not isinstance(v, (dict, list)) and re.fullmatch(motif, k, re.I):
                return v
        o = list(o.values())
    if isinstance(o, list):
        for v in o:
            r = trouve(v, motif)
            if r is not None:
                return r

def annonces_de(o):
    """Le plus grand tableau d'objets ayant un titre."""
    best = []
    if isinstance(o, list) and o and all(isinstance(x, dict) and (x.get("label") or x.get("title") or x.get("name")) for x in o):
        best = o
    for v in (o.values() if isinstance(o, dict) else o if isinstance(o, list) else []):
        c = annonces_de(v)
        if len(c) > len(best):
            best = c
    return best

def km(a, b):
    x = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(x, math.radians(b[0] - a[0])) * 6371

def position(a, depart):
    lat, lon = trouve(a, "lat|latitude"), trouve(a, "lng|lon|longitude")
    ville = trouve(a, "city|cityName|locality|addressLocality")
    if lat and lon:
        return float(lat), float(lon), ville
    if not ville:
        return None
    params = dict(nom=ville, fields="centre", boost="population", limit=5)
    cp = trouve(a, "postal_?code|zip|zipCode")
    if cp:
        params["codePostal"] = cp
    res = get("https://geo.api.gouv.fr/communes", **params)
    exactes = [c for c in res if c["nom"].lower() == str(ville).lower()]
    pts = [(c["centre"]["coordinates"][1], c["centre"]["coordinates"][0], c["nom"]) for c in exactes or res]
    return min(pts, key=lambda p: km(depart, p), default=None)

def minutes(depart, dest):
    d = datetime.now(ZoneInfo("Europe/Paris")) + timedelta(days=1)
    while d.weekday() > 4:
        d += timedelta(days=1)
    res = get("https://api.transitous.org/api/v6/plan",
              fromPlace=f"{depart[0]},{depart[1]}", toPlace=f"{dest[0]},{dest[1]}",
              time=d.replace(hour=8, minute=0, second=0, microsecond=0).isoformat())
    t = [i["duration"] / 60 for i in res.get("itineraries", []) + res.get("direct", [])]
    return round(min(t)) if t else None

def main():
    etat = json.loads(ETAT.read_text()) if ETAT.exists() else {"vues": [], "trajets": {}}
    g = get("https://data.geopf.fr/geocodage/search", q=ADRESSE, limit=1)["features"][0]["geometry"]["coordinates"]
    depart = (g[1], g[0])
    data = get(SOURCE)
    annonces = annonces_de(data)
    print(len(annonces), "annonces lues")
    if not annonces:
        sys.exit("Format inattendu : " + json.dumps(data)[:1500])
    print("Exemple :", json.dumps(annonces[0])[:1500])
    envoyees = erreurs = calculs = 0
    for a in annonces:
        titre = a.get("label") or a.get("title") or a.get("name")
        ident = str(a.get("id") or a.get("token") or a.get("slug") or a.get("url") or f"{titre}|{trouve(a, 'city')}")
        if ident in etat["vues"]:
            continue
        try:
            p = position(a, depart)
            if p and km(depart, p) <= 100:
                cle = f"{p[0]:.3f},{p[1]:.3f}"
                if cle not in etat["trajets"]:
                    if calculs >= 50:
                        continue
                    calculs += 1
                    etat["trajets"][cle] = minutes(depart, p)
                t = etat["trajets"][cle]
                if t is not None and t <= MAX_MIN:
                    slug = trouve(a, "slug|permalink|token")
                    lien = a.get("url") or a.get("applyUrl") or (f"https://taleez.com/apply/{slug}" if slug else "https://pepyto.taleez.com/")
                    ville = p[2] or "Près de Nantes"
                    notifier(f"{titre} — {ville} ({t} min)", message_candidature(titre, p[2]), lien)
                    envoyees += 1
            etat["vues"].append(ident)
        except Exception as e:
            print("Erreur sur", titre, ":", e)
            erreurs += 1
    ETAT.write_text(json.dumps(etat, ensure_ascii=False))
    print(envoyees, "notifications,", erreurs, "erreurs")
    if os.environ.get("MANUEL") == "workflow_dispatch":
        notifier("Test Pepyto", f"{len(annonces)} annonces lues, {envoyees} à portée, {erreurs} erreurs", "https://pepyto.taleez.com/")
        exemple = annonces[0]
        titre_ex = exemple.get("label") or exemple.get("title") or exemple.get("name") or "Accompagnant éducatif et social"
        ville_ex = trouve(exemple, "city|cityName|locality|addressLocality") or "Nantes"
        lien_ex = exemple.get("url") or exemple.get("applyUrl") or "https://pepyto.taleez.com/"
        notifier(f"[TEST] {titre_ex} — {ville_ex} (25 min)", message_candidature(titre_ex, ville_ex), lien_ex)

main()
