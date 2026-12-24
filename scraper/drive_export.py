"""Exporte des tableaux TSV lus par les tableurs Google (IMPORTDATA) : ils se mettent à jour tout seuls."""
import json, os, re, sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "site", "offers.json")
OUT = os.path.join(ROOT, "site", "drive")
SALES_RE = re.compile(r"\bsales\b|vente|commercial|client solutions|client service|coverage|distribution|relationship|broker", re.I)

def clean(v):
    return re.sub(r"[\t\r\n]+", " ", str(v or "")).strip()

def write(name, rows):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        for r in rows:
            f.write("\t".join(clean(x) for x in r) + "\n")

def main():
    offers = json.load(open(SRC, encoding="utf-8"))["offers"]
    delais = [["Société", "Intitulé", "Ville", "Publiée le", "Début du stage", "Écart (jours)", "Poste", "Date utilisée"]]
    sales = [["Société", "Intitulé", "Ville", "Poste", "Compétences citées"]]
    for o in offers:
        if o.get("missing") or o.get("unconf"):
            continue
        pub = (o.get("published") or "")[:10] if not o.get("pub30") else ""
        src = "Publication"
        if not pub and not o.get("baseline") and o.get("first_seen"):
            pub, src = o["first_seen"][:10], "Repérage par le robot"
        st = o.get("start") or ""
        if o.get("front_office") and re.match(r"\d{4}-\d{2}-\d{2}$", pub) and re.match(r"\d{4}-\d{2}$", st):
            d0 = date.fromisoformat(pub)
            d1 = date(int(st[:4]), int(st[5:7]), 1)
            gap = (d1 - d0).days
            if 0 <= gap <= 400:
                delais.append([o.get("company"), o.get("title"), o.get("city"), pub, st + "-01", gap, o.get("role"), src])
        role = o.get("role") or ""
        if role.startswith("Sales") or (o.get("front_office") and SALES_RE.search(o.get("title") or "")):
            sales.append([o.get("company"), o.get("title"), o.get("city"), role or "Sales", ", ".join(o.get("skills") or [])])
    delais[1:] = sorted(delais[1:], key=lambda r: (str(r[0]), str(r[3])))
    sales[1:] = sorted(sales[1:], key=lambda r: (str(r[0]), str(r[1])))
    write("delais.tsv", delais)
    write("annonces_sales.tsv", sales)
    print(f"drive_export: {len(delais)-1} délais, {len(sales)-1} annonces de sales")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("drive_export: erreur", e, file=sys.stderr)
