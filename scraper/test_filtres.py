"""Test des chiffres des filtres (site/index.html) : pour chaque case, chiffre affiché = nombre d'offres obtenu en cliquant.
À lancer avant de publier index.html :  python scraper/test_filtres.py   (navigateur Playwright ; aucune donnée personnelle, aucun envoi).
Teste à 1440 et 375 px, avec plusieurs combinaisons de filtres, des offres masquées et des favoris inventés pour le test."""
import functools, glob, http.server, json, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parent.parent / "site"
CAS = [{"tFO": True}, {}, {"tFO": True, "fStart": "2027-01"}, {"tFO": True, "fStart": "2027-07|2027-08|2027-09", "tStartNone": True}, {"tFO": True, "tSales": True},
       {"tFO": True, "fZone": "Europe", "fStruct": "Banque"}, {"tFO": True, "fCity": "Paris|Londres", "fRole": "Sales|Trading"}, {"tFO": True, "fDur": "6"}, {"fDur": "none", "fZone": "Asie-Pacifique"},
       {"tFO": True, "q": "sales paris"}, {"fCo": "BP"}, {"fCo": "Deutsche Bank", "tFO": True}, {"tFO": True, "tHid": True}, {"tFav": True}, {"tFO": True, "fSort": "7d", "fStart": "2027-02"},
       {"tFO": True, "fMetier": "Front office", "fLang": "en", "fVisa": "nodroit"}, {"fYear": "2028", "tNoLang": True}, {"tFO": True, "fStart": "2027-07", "fZone": "Amérique latine", "fStruct": "Commodities"}]
JS = r"""async (cas)=>{
  const err=[],res=s=>{const m=D.offers.filter(o=>match(o,{...s,tStartNone:false}));return m.length},num=t=>+String(t||'0').replace(/[^\d]/g,'');let n=0;
  for(const c of cas){const z={};FIELDS.forEach(f=>z[f]='');TOGS.forEach(t=>z[t]=false);z.fSort='recent';setState({...z,...c});const s=state(),nom=JSON.stringify(c);
    for(const f in {...c}){if(c[f]&&String(s[f])!==String(c[f]))err.push(nom+' : filtre '+f+' perdu ('+s[f]+')')}
    const aff=num(document.querySelector('#count b').textContent);n++;if(aff!==res(s))err.push(nom+' : total '+aff+' / '+res(s));
    for(const id of MS){const pris=new Set(msVals(id)),vus=[...msBox(id).querySelectorAll('.mso')].map(l=>[l.firstElementChild.value,num(l.lastElementChild.textContent),!l.classList.contains('z')]);
      for(const[k,x,vu]of vus){const r=res({...s,[id]:k});n++;if(x!==r)err.push(`${nom} : ${id} ${k} affiche ${x}, donne ${r}`);if(!vu&&(r||pris.has(k)))err.push(`${nom} : ${id} ${k} caché`)}
      for(const k of pris)if(!vus.some(v=>v[0]===k&&v[2]))err.push(`${nom} : ${id} ${k} coché mais absent`)}
    for(const id in LISTE)for(const o of [...$(id).options].slice(1)){const x=num((o.textContent.match(/\(([^()]*)\)$/)||[])[1]),r=res({...s,[id]:o.value});n++;if(x!==r)err.push(`${nom} : ${id} ${o.value} affiche ${x}, donne ${r}`)}
    for(const t of BASCULES){const x=num(document.querySelector(`[data-n="${t}"]`).textContent),r=res({...s,[t]:true});n++;if(x!==r)err.push(`${nom} : ${t} affiche ${x}, donne ${r}`)}
    for(const co of Object.keys(META)){const r=res({...s,fCo:co});n++;if((NB.fCo[co]||0)!==r)err.push(`${nom} : société ${co} affiche ${NB.fCo[co]||0}, donne ${r}`)}
  }
  // vrais clics : on coche chaque mois, zone et structure visibles, l'une après l'autre
  setState({tFO:true,fSort:'recent'});
  for(const id of ['fStart','fZone','fStruct','fRole']){for(const v of [...msBox(id).querySelectorAll('.mso:not(.z) input')].map(i=>i.value)){const q=()=>[...msBox(id).querySelectorAll('.mso input')].find(i=>i.value===v),l=q().parentNode,x=num(l.lastElementChild.textContent);q().click();const r=num(document.querySelector('#count b').textContent);n++;if(x!==r)err.push(`clic ${id} ${v} : ${x} → ${r}`);q().click()}}
  const t0=performance.now();for(let i=0;i<20;i++)poseCompteurs(state());return{n,err,ms:Math.round((performance.now()-t0)/20*10)/10,deborde:document.documentElement.scrollWidth>innerWidth}}"""


def main():
    class Muet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    h = functools.partial(Muet, directory=str(SITE))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    data, ko = (SITE / "offers.json").read_text(encoding="utf-8"), 0
    ids = [o["id"] for o in json.loads(data)["offers"] if o.get("front_office")]
    exe = next(iter(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")), None)
    with sync_playwright() as p:
        b = p.chromium.launch(**({"executable_path": exe} if exe else {}))
        for w, hh in ((1440, 900), (375, 812)):
            g = b.new_context(viewport={"width": w, "height": hh}, service_workers="block").new_page()
            js = []
            g.on("pageerror", lambda e: js.append(str(e)))
            g.route("**/*", lambda r: r.fulfill(body=data, content_type="application/json") if "offers.json" in r.request.url else r.continue_() if "127.0.0.1" in r.request.url else r.abort())
            g.add_init_script(f"localStorage.setItem('sr_hidden','{json.dumps(ids[5:12])}');localStorage.setItem('sr_favs','{json.dumps(ids[20:30])}');")
            g.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
            for _ in range(60):
                g.wait_for_timeout(300)
                if g.evaluate("()=>typeof D!=='undefined'&&!!D.offers&&D.offers.length>100"):
                    break
            g.wait_for_timeout(1000)
            r = g.evaluate(JS, CAS)
            ko += len(r["err"]) + len(js) + bool(r["deborde"])
            print(f"{w} px : {r['n']} chiffres comparés, {len(r['err'])} faux, calcul {r['ms']} ms, débordement {r['deborde']}, erreurs de script {js}")
            print("\n".join(r["err"][:25]))
        b.close()
    print(f"{ko} problème(s)")
    return 1 if ko else 0


if __name__ == "__main__":
    sys.exit(main())
