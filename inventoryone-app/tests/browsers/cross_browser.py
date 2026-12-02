"""Prova l'interfaccia con Firefox e con WebKit (il motore di Safari) tramite Selenium.
Chromium (Chrome, Edge) è coperto da tests/e2e/e2e.js.

    python cross_browser.py firefox|webkit [cartella-screenshot]

Serve il server avviato con i dati di esempio (BASE, predefinito http://localhost:8765).
- firefox:  Selenium Grid su :4444 (es. docker run -d --network host selenium/standalone-firefox)
- webkit:   WebKitWebDriver (pacchetto webkit2gtk-driver) e un display, es.  Xvfb :98 -extension MIT-SHM &  poi DISPLAY=:98
"""
import os
import sys
import time

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import Select, WebDriverWait

BASE = os.getenv("BASE", "http://localhost:8765")
PASSWORD = os.getenv("ADMIN_PASSWORD", "Admin-Password-1")   # la password di «Abilita admin»
failed = 0


def check(name, cond, extra=None):
    global failed
    if not cond:
        failed += 1
    print(("  ok   " if cond else "  FAIL ") + name + ("" if cond or extra is None else f"  → {extra}"), flush=True)


def make(engine):
    if engine == "firefox":
        o = webdriver.FirefoxOptions()
        o.add_argument("-headless")
        return webdriver.Remote(os.getenv("GRID", "http://localhost:4444"), options=o)
    if engine == "webkit":
        from selenium.webdriver.webkitgtk.options import Options
        from selenium.webdriver.webkitgtk.service import Service
        o = Options()
        o.binary_location = "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/MiniBrowser"
        o.add_argument("--automation")
        return webdriver.WebKitGTK(options=o, service=Service("/usr/bin/WebKitWebDriver"))
    raise SystemExit("Motore sconosciuto: usa firefox oppure webkit (Chromium è coperto da tests/e2e/e2e.js)")


def main():
    engine = sys.argv[1]
    shots = sys.argv[2] if len(sys.argv) > 2 else None
    d = make(engine)
    d.set_window_size(1400, 900)
    js = d.execute_script
    wait = lambda f, t=10: WebDriverWait(d, t).until(f)  # noqa: E731
    q = lambda sel: d.find_element(By.CSS_SELECTOR, sel)  # noqa: E731
    qa = lambda sel: d.find_elements(By.CSS_SELECTOR, sel)  # noqa: E731
    text = lambda sel: " ".join(q(sel).text.split())  # noqa: E731
    shot = lambda n: shots and d.save_screenshot(os.path.join(shots, f"{engine}-{n}.png"))  # noqa: E731
    # raccoglie gli errori JavaScript delle pagine (resta attivo finché non si ricarica)
    hook = "window.__errs = window.__errs || []; if (!window.__hooked) { window.__hooked = 1; window.addEventListener('error', (e) => window.__errs.push(String(e.message))); window.addEventListener('unhandledrejection', (e) => window.__errs.push('promise: ' + (e.reason && e.reason.message || e.reason))); }"
    errors = []

    def collect():
        try:
            errors.extend(js("return window.__errs || []") or [])
        except Exception:
            pass

    def go(path, settle=1.2):
        collect()
        d.get(BASE + path)
        js(hook)
        time.sleep(settle)

    ua = js("return navigator.userAgent")
    print(f"{engine}: {ua}")

    print("Accesso: niente login, «Abilita admin» per modificare")
    d.get(BASE + "/director?page=clienti")
    wait(lambda _: len(qa(".inv-clients tbody tr")) > 0)
    check("senza login l'elenco clienti si legge", "/login" not in d.current_url, d.current_url)
    check("sola lettura: niente «Aggiungi cliente»", "Sola lettura" in text('[data-draw="userbar"]') and not q(".inv-addcl").is_displayed())
    q('[data-draw="userbar"] .as-admin').click()
    wait(lambda _: len(qa("dialog[open] input[type=password]")) == 1)
    q("dialog[open] input[type=password]").send_keys("sbagliata")
    q("dialog[open] .as-primary").click()
    wait(lambda _: q("dialog[open] .us-err").text != "")
    check("password errata: messaggio", "non corretta" in q("dialog[open] .us-err").text, q("dialog[open] .us-err").text)
    pw = q("dialog[open] input[type=password]")
    pw.clear()
    pw.send_keys(PASSWORD)
    q("dialog[open] .as-primary").click()
    wait(lambda _: js("return !!(window.__inv && window.__inv.store.me && window.__inv.store.me.isAdmin)"))
    wait(lambda _: len(qa(".inv-clients tbody tr")) > 0)
    check("modalità admin sulla stessa pagina (Clienti)", "page=clienti" in d.current_url and q(".inv-addcl").is_displayed(), d.current_url)

    print("Panoramica")
    go("/director")
    wait(lambda _: "8" in q("#w-host").text)
    check("widget host", "8" in text("#w-host"), text("#w-host"))
    donuts = js("return [...document.querySelectorAll('#widget .inv-pie svg')].filter((s) => s.getBoundingClientRect().width > 50 && s.querySelectorAll('path').length > 0).length")
    check("11 grafici ad anello disegnati (anche Linux)", donuts == 11, donuts)
    logos = js("return [...document.querySelectorAll('#widget .inv-logo svg')].filter((s) => s.getBoundingClientRect().width > 10).length")
    check("loghi dei vendor visibili", logos >= 11, logos)
    over = js("return document.documentElement.scrollWidth - window.innerWidth")
    check("nessuno scorrimento laterale (1400)", over <= 0, over)
    side = js("const s = document.querySelector('.inv-side').getBoundingClientRect(), c = document.querySelector('.inv-content').getBoundingClientRect(); return [Math.round(s.left), Math.round(s.right), Math.round(c.left)]")
    check("menu a sinistra, contenuto a destra", side[1] <= side[2] + 1 and side[0] >= 0, side)
    shot("panoramica")
    q('[data-vlist="Palo Alto"] h2').click()
    wait(lambda _: len(qa("#vl-t-vendor tbody tr")) > 0)
    check("clic sul vendor: elenco dei clienti", "Palo Alto" in text('[data-draw="vl_title"]'))

    print("Dettaglio cliente e modifica")
    go("/director?page=clienti&client=301245-BERTOLI+MECCANICA&view=detail")
    wait(lambda _: len(qa("#d-windowsserver tbody tr")) > 0)
    check("installazioni per vendor", len(qa("#d-windowsserver tbody tr")) == 13, len(qa("#d-windowsserver tbody tr")))
    check("attività", len(qa('[data-draw="d_attivita"] > *')) > 0)
    cols = js("const c = [...document.querySelectorAll('#d-elenco .inv-vcard')].filter((e) => !e.hidden).map((e) => Math.round(e.getBoundingClientRect().left)); return [...new Set(c)].length")
    check("schede su più colonne a 1400", cols >= 2, cols)
    shot("cliente")
    q("#dettaglio .inv-editbtn").click()
    time.sleep(0.4)
    check("in modifica: un solo «+», solo le schede con righe", len([c for c in qa("#d-elenco .inv-vcard") if c.is_displayed()]) == 11 and q(".inv-addtile").is_displayed())
    q(".inv-addtile").click()
    time.sleep(0.4)
    pk = js("const d = document.getElementById('addpick'), r = d.getBoundingClientRect(); return {open: d.open, cx: Math.round(r.left + r.width / 2), cy: Math.round(r.top + r.height / 2), vw: document.documentElement.clientWidth, vh: document.documentElement.clientHeight}")
    check("scelta del tipo aperta al centro", pk["open"] and abs(pk["cx"] - pk["vw"] / 2) < 3 and abs(pk["cy"] - pk["vh"] / 2) < 3, pk)
    shot("scelta")
    q('.inv-picktile[data-pick="Palo Alto"]').click()
    time.sleep(0.5)
    check("firewall: «Nome firewall» e «Modello»", text('[data-draw="if_lname"]') == "Nome firewall *" and text('[data-draw="if_lmodel"]') == "Modello *", text('[data-draw="if_lname"]'))
    box = js("const d = document.getElementById('instform'), r = d.getBoundingClientRect(); return {open: d.open, cx: Math.round(r.left + r.width / 2), cy: Math.round(r.top + r.height / 2), vw: document.documentElement.clientWidth, vh: document.documentElement.clientHeight}")
    check("popup installazione aperto al centro", box["open"] and abs(box["cx"] - box["vw"] / 2) < 3 and abs(box["cy"] - box["vh"] / 2) < 3, box)
    shot("popup")
    tag = "XB-" + engine[:2].upper() + str(int(time.time()) % 100000)
    q(".if-server").send_keys(tag)
    q(".if-product").send_keys("PA-440")
    q(".if-version").send_keys("11.1.2")
    q(".if-save").click()
    wait(lambda _: tag in q("#d-paloalto").text)
    check("installazione aggiunta e visibile", True)
    check("popup chiuso dopo il salvataggio", js("return !document.getElementById('instform').open"))
    row = [r for r in qa("#d-paloalto tbody tr") if tag in r.text][0]
    row.find_element(By.CSS_SELECTOR, '.inv-rowbtn[data-act="dis"]').click()
    wait(lambda _: any(tag in r.text and "Ripristina" in r.text for r in qa("#d-paloalto tbody tr")))
    row = [r for r in qa("#d-paloalto tbody tr") if tag in r.text][0]
    row.find_element(By.CSS_SELECTOR, '.inv-rowbtn[data-act="del"]').click()
    time.sleep(0.3)
    row = [r for r in qa("#d-paloalto tbody tr") if tag in r.text][0]
    row.find_element(By.CSS_SELECTOR, '.inv-rowbtn[data-act="del"]').click()
    wait(lambda _: tag not in q("#d-paloalto").text)
    check("dismissione ed eliminazione in due passaggi", True)
    q(".inv-addtile").click()
    time.sleep(0.3)
    q('.inv-picktile[data-pick="Windows Server"]').click()
    time.sleep(0.4)
    check("Windows Server: il modello non si chiede", not q(".if-product").is_displayed())
    q(".if-server").send_keys(Keys.ESCAPE)
    time.sleep(0.4)
    check("Esc chiude il popup", js("return !document.getElementById('instform').open"))
    q(".inv-addtile").click()
    time.sleep(0.3)
    q('.inv-picktile[data-pick="__host"]').click()
    time.sleep(0.4)
    check("host: popup aperto", js("return document.getElementById('hostform').open"))
    q(".hf-name").send_keys(Keys.ESCAPE)
    time.sleep(0.3)
    check("Esc chiude il popup dell'host", js("return !document.getElementById('hostform').open"))

    print("Utenti, lingua, filtri")
    go("/director?page=utenti", 1.5)
    wait(lambda _: len(qa('tbody[data-draw="us_rows"] tr')) >= 1)
    check("pagina utenti (senza registro delle modifiche)", len(qa('tbody[data-draw="us_audit"]')) == 0)
    q('.inv-lang button[data-lang="de"]').click()
    time.sleep(0.5)
    check("tedesco", text("#pagina-utenti h1") == "Benutzer", text("#pagina-utenti h1"))
    q('.inv-lang button[data-lang="de"]')
    go("/director?page=filtri")
    wait(lambda _: len(qa('tbody[data-draw="fl_rows"] tr')) > 20)
    Select(q('.fl-sel[data-f="vendor"]')).select_by_visible_text("Windows Server")
    time.sleep(0.4)
    n = len(qa('tbody[data-draw="fl_rows"] tr'))
    check("panoramica dettagliata: filtro vendor", n == 13, n)

    print("Finestra stretta (telefono) e media (tablet)")
    for w, h, label in ((390, 800, "telefono"), (820, 1000, "tablet")):
        d.set_window_size(w, h)
        time.sleep(0.3)
        iw = js("return window.innerWidth")
        if iw > w + 40:  # alcuni browser da scrivania non scendono sotto una larghezza minima
            print(f"  --   {label}: questo browser non stringe la finestra sotto {iw}px, salto")
            continue
        for name, path in (("panoramica", "/director"), ("cliente", "/director?page=clienti&client=301245-BERTOLI+MECCANICA&view=detail"), ("filtri", "/director?page=filtri"), ("utenti", "/director?page=utenti")):
            go(path, 1.3)
            over = js("return document.documentElement.scrollWidth - window.innerWidth")
            check(f"{label} {iw}px · {name}: niente scorrimento laterale", over <= 1, over)
            if name in ("panoramica", "cliente"):
                shot(f"{label}-{name}")
    d.set_window_size(1400, 900)
    collect()
    check("nessun errore JavaScript", not errors, errors[:5])
    d.quit()
    print(f"\n{engine}: " + ("tutto ok" if not failed else f"{failed} controlli falliti"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
