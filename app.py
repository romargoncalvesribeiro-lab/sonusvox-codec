import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import Depends, FastAPI, Form, HTTPException, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from livekit import api

app = FastAPI()
security = HTTPBasic()
BASE = Path(__file__).parent
DATA_DIR = Path("/data") if Path("/data").exists() else BASE
DB_PATH = DATA_DIR / "sonusvox.db"

LIVEKIT_URL = os.getenv("LIVEKIT_URL", "wss://sonusvox-livekit.lnsezg.easypanel.host")
LIVEKIT_KEY = os.getenv("LIVEKIT_KEY", "")
LIVEKIT_SECRET = os.getenv("LIVEKIT_SECRET", "")
ADMIN_USER = os.getenv("ADMIN_USER", "sonusvox")
ADMIN_PASS = os.getenv("ADMIN_PASS", os.getenv("STUDIO_PASS", "admin2026"))

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS radios (slug TEXT PRIMARY KEY, nome TEXT NOT NULL, usuario TEXT UNIQUE, senha TEXT, pin TEXT, codigo_ativacao TEXT, expira_em TEXT NOT NULL, ativo INTEGER DEFAULT 1)")
        if c.execute("SELECT COUNT(*) FROM radios").fetchone()[0] == 0:
            u = os.getenv("STUDIO_USER", "sonusvox")
            s = os.getenv("STUDIO_PASS", "radio2026")
            p = os.getenv("REPORTER_PIN", "1234")
            exp = (datetime.utcnow() + timedelta(days=365)).strftime("%Y-%m-%d")
            c.execute("INSERT INTO radios (slug,nome,usuario,senha,pin,codigo_ativacao,expira_em,ativo) VALUES (?,?,?,?,?,?,?,1)", ("sonusvox", "SonusVox Matriz", u, s, p, "", exp))

init_db()

def radio_valida(row) -> bool:
    return bool(row and row["ativo"] and row["expira_em"] >= datetime.utcnow().strftime("%Y-%m-%d"))

def verificar_admin(credentials: HTTPBasicCredentials = Depends(security)):
    if not (secrets.compare_digest(credentials.username, ADMIN_USER) and secrets.compare_digest(credentials.password, ADMIN_PASS)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Admin", headers={"WWW-Authenticate": 'Basic realm="Admin"'})
    return credentials.username

def verificar_radio(credentials: HTTPBasicCredentials = Depends(security)):
    with db() as c:
        row = c.execute("SELECT * FROM radios WHERE usuario=?", (credentials.username.strip(),)).fetchone()
    if not row or not row["senha"] or not secrets.compare_digest(credentials.password, row["senha"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Login invalido", headers={"WWW-Authenticate": 'Basic realm="Estudio"'})
    if not radio_valida(row):
        raise HTTPException(status_code=403, detail="Assinatura vencida")
    return dict(row)

def criar_jwt(identidade: str, nome: str, sala: str) -> str:
    grants = api.VideoGrants(room_join=True, room=sala, can_publish=True, can_subscribe=True, can_publish_data=True)
    return api.AccessToken(LIVEKIT_KEY, LIVEKIT_SECRET).with_identity(identidade).with_name(nome).with_ttl(timedelta(hours=8)).with_grants(grants).to_jwt()

def ler_sdk() -> str:
    sdk_file = BASE / "livekit-client-2.25.0.umd.js"
    return sdk_file.read_text(encoding="utf-8") if sdk_file.exists() else ""

@app.get("/logo.png")
async def get_logo():
    return FileResponse(BASE / "logo.png")

@app.get("/icone.png")
@app.get("/icon-192.png")
@app.get("/icon-512.png")
async def get_icone():
    return FileResponse(BASE / "icone.png")

@app.get("/")
@app.get("/estudio")
async def mesa_estudio(radio: dict = Depends(verificar_radio)):
    html = (BASE / "index.html").read_text(encoding="utf-8")
    sdk = ler_sdk()
    if sdk:
        html = re.sub(r"\x3cscript[^\x3e]*livekit-client[^\x3e]*\x3e\x3c/script\x3e", lambda _: f"\x3cscript\x3e\n{sdk}\n\x3c/script\x3e", html)
    topo = f"\x3cdiv style='background:#0b1118;border-bottom:1px solid #253445;padding:6px 14px;display:flex;align-items:center;justify-content:space-between'\x3e\x3cdiv style='display:flex;align-items:center;gap:10px'\x3e\x3cimg src='/logo.png' style='height:36px;border-radius:6px'\x3e\x3cspan style='color:#38bdf8;font-size:12px;font-weight:800'\x3e{radio['nome'].upper()}\x3c/span\x3e\x3c/div\x3e\x3cspan style='color:#8fa3b8;font-size:11px'\x3eValidade: {radio['expira_em']}\x3c/span\x3e\x3c/div\x3e"
    return HTMLResponse(html.replace("\x3cbody\x3e", "\x3cbody\x3e" + topo, 1))

@app.get("/reporter")
async def tela_reporter():
    html = (BASE / "reporter.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("/*SDK_AQUI*/", ler_sdk()))

@app.get("/manifest.json")
async def manifest_pwa():
    return JSONResponse({"id": "/reporter", "name": "SONUSVOX Broadcast", "short_name": "SonusVox", "start_url": "/reporter", "scope": "/", "display": "standalone", "background_color": "#0b1118", "theme_color": "#0b1118", "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"}, {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}]})

@app.get("/sw.js")
async def service_worker():
    return HTMLResponse("self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('fetch',e=>{});", media_type="application/javascript")

@app.post("/token/estudio")
@app.post("/token/lab-esportes/estudio")
async def token_estudio(radio: dict = Depends(verificar_radio)):
    sala = f"sonusvox-{radio['slug']}"
    return {"token": criar_jwt("estudio-principal", radio["nome"], sala), "url": LIVEKIT_URL, "sala": sala, "emissora": radio["slug"]}

@app.get("/token/reporter/{canal}")
async def token_reporter(canal: str, pin: str = ""):
    with db() as c:
        row = c.execute("SELECT * FROM radios WHERE pin=?", (pin.strip(),)).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="PIN incorreto")
    if not radio_valida(row):
        raise HTTPException(status_code=403, detail="Assinatura vencida")
    num = canal.zfill(2)
    sala = f"sonusvox-{row['slug']}"
    return {"token": criar_jwt(f"reporter-teste-{num}", f"Reporter {num}", sala), "url": LIVEKIT_URL, "sala": sala, "canal": num}
ST = "\x3cstyle\x3ebody{background:#0b1118;color:#f1f5f9;font-family:system-ui;max-width:760px;margin:20px auto;padding:14px}.c{background:#131c26;border:1px solid #253445;border-radius:12px;padding:18px;margin-bottom:14px}input,button{padding:10px;border-radius:8px;border:1px solid #253445;background:#0b1118;color:#fff;font-size:14px}button{background:#10b981;color:#042218;font-weight:800;border:none;cursor:pointer}.b1{background:#38bdf8;color:#06131d}.b2{background:#ef4444;color:#fff}.box{background:#0b1118;border:1px solid #253445;border-radius:8px;padding:12px;margin:10px 0;font-size:13px;line-height:1.6}table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:8px;border-bottom:1px solid #253445;text-align:left}\x3c/style\x3e"

@app.get("/ativar")
async def f_at(msg: str = ""):
    return HTMLResponse(f"\x3c!DOCTYPE html\x3e\x3chtml\x3e\x3chead\x3e\x3cmeta charset='utf-8'\x3e\x3cmeta name='viewport' content='width=device-width,initial-scale=1'\x3e{ST}\x3c/head\x3e\x3cbody\x3e\x3cdiv class='c'\x3e\x3cimg src='/logo.png' style='height:52px;border-radius:8px;margin-bottom:8px'\x3e\x3ch2\x3eAtivar Emissora · Easy Codec SONUSVOX\x3c/h2\x3e\x3cp style='color:#ef4444;font-weight:700'\x3e{msg}\x3c/p\x3e\x3cform method='post' action='/ativar' style='display:flex;flex-direction:column;gap:10px'\x3e\x3clabel\x3e1. Código de Ativação:\x3c/label\x3e\x3cinput name='codigo' placeholder='Ex: ATIVAR-1234' required\x3e\x3clabel\x3e2. Usuário da Mesa:\x3c/label\x3e\x3cinput name='usuario' placeholder='Ex: radionovidade' required\x3e\x3clabel\x3e3. Senha da Mesa:\x3c/label\x3e\x3cinput name='senha' type='password' required\x3e\x3clabel\x3e4. PIN dos Repórteres:\x3c/label\x3e\x3cinput name='pin' inputmode='numeric' placeholder='Ex: 4821' required\x3e\x3cbutton style='margin-top:8px;padding:13px'\x3eSALVAR E LIBERAR SISTEMA\x3c/button\x3e\x3c/form\x3e\x3c/div\x3e\x3c/body\x3e\x3c/html\x3e")

@app.post("/ativar")
async def s_at(codigo: str = Form(...), usuario: str = Form(...), senha: str = Form(...), pin: str = Form(...)):
    u_limpo, s_limpa, p_limpo = usuario.strip().lower().replace(" ", ""), senha.strip(), pin.strip()
    with db() as c:
        r = c.execute("SELECT * FROM radios WHERE codigo_ativacao=? AND codigo_ativacao!=''", (codigo.strip(),)).fetchone()
        if not r:
            return RedirectResponse("/ativar?msg=Codigo+invalido", status_code=303)
        if c.execute("SELECT 1 FROM radios WHERE pin=? AND slug!=?", (p_limpo, r["slug"])).fetchone():
            return RedirectResponse("/ativar?msg=PIN+ja+em+uso", status_code=303)
        try:
            c.execute("UPDATE radios SET usuario=?,senha=?,pin=?,codigo_ativacao='' WHERE slug=?", (u_limpo, s_limpa, p_limpo, r["slug"]))
        except sqlite3.IntegrityError:
            return RedirectResponse("/ativar?msg=Usuario+ja+existe", status_code=303)
    h = "https://studio." + "sonusvox.com.br"
    return HTMLResponse(f"\x3c!DOCTYPE html\x3e\x3chtml\x3e\x3chead\x3e\x3cmeta charset='utf-8'\x3e\x3cmeta name='viewport' content='width=device-width,initial-scale=1'\x3e{ST}\x3c/head\x3e\x3cbody\x3e\x3cdiv class='c'\x3e\x3cimg src='/logo.png' style='height:52px;border-radius:8px;margin-bottom:8px'\x3e\x3ch2 style='color:#10b981'\x3eEmissora Ativada!\x3c/h2\x3e\x3cdiv class='box'\x3e\x3cb\x3eMESA DO ESTÚDIO:\x3c/b\x3e {h}\x3cbr\x3eUsuário: \x3cb\x3e{u_limpo}\x3c/b\x3e | Senha: \x3cb\x3e{s_limpa}\x3c/b\x3e\x3cbr\x3e\x3cbr\x3e\x3cb\x3eCELULARES REPÓRTERES:\x3c/b\x3e {h}/reporter\x3cbr\x3ePIN: \x3cb\x3e{p_limpo}\x3c/b\x3e\x3c/div\x3e\x3ca href='/'\x3e\x3cbutton style='width:100%;padding:14px'\x3eABRIR MESA AGORA\x3c/button\x3e\x3c/a\x3e\x3c/div\x3e\x3c/body\x3e\x3c/html\x3e")

@app.get("/admin")
async def p_adm(_: str = Depends(verificar_admin)):
    with db() as c:
        rows = c.execute("SELECT * FROM radios ORDER BY expira_em DESC").fetchall()
    tr = ""
    for r in rows:
        cod = r["codigo_ativacao"] or ""
        bm = f"\x3cbutton type='button' class='b1' onclick=\"copiarEmail('{r['nome']}','{cod}')\"\x3eE-mail\x3c/button\x3e " if cod else ""
        tr += f"\x3ctr\x3e\x3ctd\x3e\x3cb\x3e{r['nome']}\x3c/b\x3e\x3cbr\x3e\x3csmall\x3e{r['slug']}\x3c/small\x3e\x3c/td\x3e\x3ctd\x3e{r['usuario'] or 'Aguardando'}\x3cbr\x3e\x3csmall\x3eCod:{cod or '-'} | PIN:{r['pin'] or '-'}\x3c/small\x3e\x3c/td\x3e\x3ctd\x3e{r['expira_em']}\x3cbr\x3e\x3cb\x3e{'ATIVA' if radio_valida(r) else 'VENCIDA'}\x3c/b\x3e\x3c/td\x3e\x3ctd\x3e{bm}\x3cform method='post' action='/admin/renovar' style='display:inline'\x3e\x3cinput type='hidden' name='slug' value='{r['slug']}'\x3e\x3cbutton class='b1'\x3e+30d\x3c/button\x3e\x3c/form\x3e \x3cform method='post' action='/admin/reset' style='display:inline'\x3e\x3cinput type='hidden' name='slug' value='{r['slug']}'\x3e\x3cbutton class='b2'\x3eReset\x3c/button\x3e\x3c/form\x3e\x3c/td\x3e\x3c/tr\x3e"
    js = "\x3cscript\x3efunction copiarEmail(n,c){const h='https://studio.'+'sonusvox.com.br';const t='Olá, equipe da '+n+'!\\n\\nPASSO 1 — ATIVAÇÃO: '+h+'/ativar\\nCódigo: '+c+'\\n\\nPASSO 2 — MESA ESTÚDIO: '+h+'\\n\\nPASSO 3 — CELULARES REPÓRTERES: '+h+'/reporter\\n\\nEquipe SONUSVOX';navigator.clipboard.writeText(t);alert('E-mail copiado para '+n);}\x3c/script\x3e"
    return HTMLResponse(f"\x3c!DOCTYPE html\x3e\x3chtml\x3e\x3chead\x3e\x3cmeta charset='utf-8'\x3e\x3cmeta name='viewport' content='width=device-width,initial-scale=1'\x3e{ST}\x3c/head\x3e\x3cbody\x3e\x3cdiv class='c'\x3e\x3cimg src='/logo.png' style='height:52px;border-radius:8px;margin-bottom:8px'\x3e\x3ch2\x3eSONUSVOX · Assinaturas\x3c/h2\x3e\x3cform method='post' action='/admin/nova' style='display:flex;gap:8px;flex-wrap:wrap'\x3e\x3cinput name='nome' placeholder='Nome da Radio' required\x3e\x3cinput name='slug' placeholder='ID (ex: cidadefm)' required\x3e\x3cinput name='dias' type='number' value='30' style='width:80px'\x3e\x3cbutton\x3eCADASTRAR\x3c/button\x3e\x3c/form\x3e\x3c/div\x3e\x3cdiv class='c'\x3e\x3ctable\x3e\x3ctr\x3e\x3cth\x3eEmissora\x3c/th\x3e\x3cth\x3eAcesso/Cod\x3c/th\x3e\x3cth\x3eVencimento\x3c/th\x3e\x3cth\x3eAcoes\x3c/th\x3e\x3c/tr\x3e{tr}\x3c/table\x3e\x3c/div\x3e{js}\x3c/body\x3e\x3c/html\x3e")

@app.post("/admin/nova")
async def a_nov(nome: str = Form(...), slug: str = Form(...), dias: int = Form(30), _: str = Depends(verificar_admin)):
    cod = "ATIVAR-" + str(secrets.randbelow(9000) + 1000)
    exp = (datetime.utcnow() + timedelta(days=dias)).strftime("%Y-%m-%d")
    sl = "".join(x for x in slug.lower() if x.isalnum())
    with db() as c:
        c.execute("INSERT OR REPLACE INTO radios (slug,nome,codigo_ativacao,expira_em,ativo) VALUES (?,?,?,?,1)", (sl, nome.strip(), cod, exp))
    return RedirectResponse("/admin", status_code=303)

@app.post("/admin/renovar")
async def a_ren(slug: str = Form(...), _: str = Depends(verificar_admin)):
    with db() as c:
        r = c.execute("SELECT expira_em FROM radios WHERE slug=?", (slug,)).fetchone()
        base = max(datetime.utcnow(), datetime.strptime(r["expira_em"], "%Y-%m-%d"))
        c.execute("UPDATE radios SET expira_em=?,ativo=1 WHERE slug=?", ((base + timedelta(days=30)).strftime("%Y-%m-%d"), slug))
    return RedirectResponse("/admin", status_code=303)

@app.post("/admin/reset")
async def a_res(slug: str = Form(...), _: str = Depends(verificar_admin)):
    cod = "ATIVAR-" + str(secrets.randbelow(9000) + 1000)
    with db() as c:
        c.execute("UPDATE radios SET senha=NULL,pin=NULL,codigo_ativacao=? WHERE slug=?", (cod, slug))
    return RedirectResponse("/admin", status_code=303)
