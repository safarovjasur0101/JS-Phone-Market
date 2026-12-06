"""JS PHONE MARKET & SERVICE — Telegram bot + Mini App, Python 3.10+."""
import os, sys, json, time, hmac, hashlib, sqlite3, base64, re, threading, urllib.request, urllib.parse, secrets
import shutil, subprocess
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from contextlib import contextmanager
import urllib.error, ssl, socket, getpass, warnings


# ═══════════════ SOZLAMALAR ═══════════════
# Token faqat o'zingizning kompyuteringizda saqlansin.
BOT_TOKEN_LOCAL = ""
ADMIN_ID_LOCAL = 0
MINI_APP_URL = ""
INSTANCE = secrets.token_hex(16)
BUSINESS_PHONE_LOCAL = ""  # Faqat ommaga ruxsatli ish raqami
BUSINESS_TELEGRAM_LOCAL = ""  # Alohida, ommaviy BIZNES akkaunt/bot; shaxsiy profil emas
# ═══════════════════════════════════════════

ROOT = Path(__file__).resolve().parent

# main.py dagi aniq yozilgan token eski .env qiymatidan ustun.
# Tokenlarni terminalga chiqarmaymiz; yashirin kiritish ham mumkin.
ENV_FILE = ROOT / ".env"
DOTENV = {}
if ENV_FILE.is_file():
    try:
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                DOTENV[k.strip()] = v.strip().strip('"').strip("'")
    except (OSError, UnicodeError):
        print("[SOZLAMA] .env faylini o'qib bo'lmadi.")
for k, v in DOTENV.items():
    if k != "BOT_TOKEN":
        os.environ.setdefault(k, v)
TOKEN_CANDIDATES = [
    ("main.py", BOT_TOKEN_LOCAL.strip()),
    ("Windows muhiti", os.getenv("BOT_TOKEN", "").strip()),
    (".env", DOTENV.get("BOT_TOKEN", "").strip()),
]
TOKEN_SOURCE, TOKEN = next(((label, value) for label, value in TOKEN_CANDIDATES if value), ("kiritilmagan", ""))
TOKEN_CONFLICT = len({value for _, value in TOKEN_CANDIDATES if value}) > 1
EXPECTED_BOT = "JSPhoneMarket_bot"
try:
    ADMIN = int(ADMIN_ID_LOCAL or os.getenv("ADMIN_ID", "0") or 0)
except ValueError:
    print("[SOZLAMA] ADMIN_ID butun son bo'lishi kerak. Admin vaqtincha o'chirilgan.")
    ADMIN = 0
WEB_URL = os.getenv("WEBAPP_URL", MINI_APP_URL).rstrip("/")
def configured_origin(url):
    try:
        u=urllib.parse.urlparse(url)
        return u.scheme+"://"+u.netloc if u.scheme=="https" and u.hostname and not u.username and not u.password else ""
    except ValueError:return ""
WEB_URL = ""  # Set after the public endpoint has passed its self-check.
FRONTEND_ORIGIN = "https://safarovjasur0101.github.io"
DEMO = "--demo" in sys.argv
PORT = int(os.getenv("PORT", "8000"))
BUSINESS_PHONE = os.getenv("BUSINESS_PHONE", BUSINESS_PHONE_LOCAL).strip()
BUSINESS_TELEGRAM = os.getenv("BUSINESS_TELEGRAM", BUSINESS_TELEGRAM_LOCAL).strip().lstrip("@")
if not re.fullmatch(r"[A-Za-z0-9_]{5,32}",BUSINESS_TELEGRAM): BUSINESS_TELEGRAM = ""

def business_contact_text():
    return ("\n📞 Ish raqami: "+BUSINESS_PHONE if BUSINESS_PHONE else "")+("\n💬 Biznes Telegram: @"+BUSINESS_TELEGRAM if BUSINESS_TELEGRAM else "")

DB = Path(os.getenv("DB_PATH", str(ROOT / ("demo.db" if DEMO else "market.db"))))
CATEGORIES = {"phone":"📱 Telefonlar","accessory":"🎧 Aksessuarlar","repair":"🔧 Ta’mirlash"}
STATUSES = {"new":"Yangi", "accepted":"Qabul qilindi", "ready":"Tayyor", "done":"Yakunlandi", "cancelled":"Bekor qilindi"}
MAX_BODY = 3_000_000

@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def initialize():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, category TEXT NOT NULL,
          name TEXT NOT NULL, description TEXT NOT NULL, price INTEGER NOT NULL,
          currency TEXT NOT NULL, stock INTEGER NOT NULL, image TEXT NOT NULL DEFAULT '',
          image_back TEXT NOT NULL DEFAULT '',
          source TEXT NOT NULL DEFAULT 'shop',
          vip_until INTEGER NOT NULL DEFAULT 0,
          owner_id INTEGER NOT NULL DEFAULT 0, published INTEGER NOT NULL DEFAULT 1,
          created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT 'new', note TEXT NOT NULL DEFAULT '',
          request_id TEXT UNIQUE NOT NULL, created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS lines(order_id INTEGER NOT NULL REFERENCES orders(id),
          item_id INTEGER NOT NULL REFERENCES items(id), name TEXT NOT NULL,
          category TEXT NOT NULL, price INTEGER NOT NULL, currency TEXT NOT NULL,
          quantity INTEGER NOT NULL, reserved INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
          message TEXT NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'new');
        """)
        # Upgrade older V1/V2 databases without deleting existing listings.
        if "image_back" not in {r["name"] for r in c.execute("PRAGMA table_info(items)")}:
            c.execute("ALTER TABLE items ADD COLUMN image_back TEXT NOT NULL DEFAULT ''")
        if "source" not in {r["name"] for r in c.execute("PRAGMA table_info(items)")}:
            c.execute("ALTER TABLE items ADD COLUMN source TEXT NOT NULL DEFAULT 'shop'")
            c.execute("UPDATE items SET source='listing' WHERE owner_id!=0 AND owner_id!=? AND category='phone'",(1 if DEMO else ADMIN,))
        if "vip_until" not in {r["name"] for r in c.execute("PRAGMA table_info(items)")}:
            c.execute("ALTER TABLE items ADD COLUMN vip_until INTEGER NOT NULL DEFAULT 0")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS vip_settings(id INTEGER PRIMARY KEY CHECK(id=1),price INTEGER NOT NULL,currency TEXT NOT NULL,days INTEGER NOT NULL);
        INSERT OR IGNORE INTO vip_settings VALUES(1,0,'UZS',7);
        CREATE TABLE IF NOT EXISTS vip_requests(id INTEGER PRIMARY KEY,item_id INTEGER NOT NULL REFERENCES items(id),user_id INTEGER NOT NULL,price INTEGER NOT NULL,currency TEXT NOT NULL,days INTEGER NOT NULL,created INTEGER NOT NULL,status TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS vip_pending ON vip_requests(item_id) WHERE status='pending';
        CREATE TABLE IF NOT EXISTS catalog_version(id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL);
        INSERT OR IGNORE INTO catalog_version VALUES(1,0);
        CREATE TRIGGER IF NOT EXISTS catalog_insert AFTER INSERT ON items BEGIN UPDATE catalog_version SET version=version+1 WHERE id=1; END;
        CREATE TRIGGER IF NOT EXISTS catalog_update AFTER UPDATE ON items BEGIN UPDATE catalog_version SET version=version+1 WHERE id=1; END;
        CREATE TRIGGER IF NOT EXISTS catalog_delete AFTER DELETE ON items BEGIN UPDATE catalog_version SET version=version+1 WHERE id=1; END;
        """)
        c.execute("CREATE TABLE IF NOT EXISTS market_migrations(name TEXT PRIMARY KEY)")
        if c.execute("INSERT OR IGNORE INTO market_migrations VALUES ('v8_ad_tariff')").rowcount:
            c.execute("UPDATE vip_settings SET price=5000,currency='UZS' WHERE id=1")
        if DEMO and not c.execute("SELECT 1 FROM items").fetchone():
            rows = [
                ("phone","iPhone 12 Pro","128 GB · Batareya 100% · Namuna",300,"USD",2),
                ("phone","Samsung Galaxy S23","256 GB · Yaxshi holat · Namuna",350,"USD",3),
                ("accessory","Type-C zaryadlovchi","20W · Namuna",90000,"UZS",12),
                ("accessory","Himoya oynasi","Modelini izohda yozing · Namuna",35000,"UZS",20),
                ("accessory","Bluetooth quloqchin","Simsiz · Namuna",150000,"UZS",8),
                ("repair","Diagnostika","Narx namuna — ustadan tasdiqlash kerak",30000,"UZS",-1),
                ("repair","Ekran almashtirish","Model va nosozlikni izohda yozing · Namuna",200000,"UZS",-1),
                ("repair","Batareya almashtirish","Model bo‘yicha aniqlanadi · Namuna",150000,"UZS",-1),
            ]
            c.executemany("INSERT INTO items(category,name,description,price,currency,stock,created) VALUES(?,?,?,?,?,?,?)", [(*r,int(time.time())) for r in rows])

def item_dict(row):
    d = dict(row)
    d.pop("owner_id", None)
    d["vip_active"]=bool(d.get("vip_until",0)>time.time() and d.get("published") and d.get("stock")!=0)
    return d

def catalog(category="", query="", admin=False, limit=150, offset=0):
    with db() as c:
        sql = "SELECT * FROM items WHERE 1=1"
        args = []
        if not admin: sql += " AND published=1"
        if category in CATEGORIES: sql += " AND category=?"; args.append(category)
        elif category=="listings": sql += " AND source='listing' AND category='phone'"
        if query: sql += " AND (name LIKE ? OR description LIKE ?)"; args += ["%"+query+"%"]*2
        if not admin:
            sql += " ORDER BY CASE WHEN vip_until>? AND stock!=0 THEN 1 ELSE 0 END DESC,id DESC LIMIT ? OFFSET ?";args += [int(time.time()),limit,offset]
        else:sql += " ORDER BY id DESC LIMIT ? OFFSET ?";args += [limit,offset]
        return [item_dict(r) for r in c.execute(sql,args)]

def catalog_revision():
    with db() as c:return str(c.execute("SELECT version FROM catalog_version WHERE id=1").fetchone()[0])+":"+str(c.execute("SELECT COUNT(*) FROM items WHERE published=1 AND stock!=0 AND vip_until>?",(int(time.time()),)).fetchone()[0])

def my_listings(uid):
    with db() as c:return [item_dict(r) for r in c.execute("SELECT * FROM items WHERE owner_id=? AND source='listing' ORDER BY id DESC LIMIT 100",(uid,))]

def register(uid):
    with db() as c: c.execute("INSERT OR IGNORE INTO users VALUES(?,?)",(uid,int(time.time())))

def safe_text(value, limit, name):
    if not isinstance(value,str): raise ValueError(name+" matn bo‘lishi kerak")
    value=value.strip()
    if len(value)>limit: raise ValueError(name+" juda uzun")
    return value

def integer(v, low, high, name):
    if isinstance(v,bool) or not re.fullmatch(r"-?\d+",str(v)): raise ValueError(name+" butun son bo‘lsin")
    x=int(v)
    if not low<=x<=high: raise ValueError(name+" noto‘g‘ri")
    return x

def image_value(value):
    if not value: return ""
    if not isinstance(value,str) or len(value)>1_300_000: raise ValueError("Rasm 900 KB dan kichik bo‘lsin")
    m=re.fullmatch(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)",value)
    if not m: raise ValueError("JPG, PNG yoki WebP rasm tanlang")
    raw=base64.b64decode(m[2],validate=True)
    if len(raw)>900_000: raise ValueError("Rasm 900 KB dan kichik bo‘lsin")
    if m[1]=="jpeg" and not raw.startswith(b"\xff\xd8\xff") or m[1]=="png" and not raw.startswith(b"\x89PNG\r\n\x1a\n") or m[1]=="webp" and not (raw.startswith(b"RIFF") and raw[8:12]==b"WEBP"):
        raise ValueError("Rasm formati noto‘g‘ri")
    return value

def owner_is_admin(uid):
    return (DEMO and uid==1) or (ADMIN>0 and uid==ADMIN)

def save_item(data, uid, admin=False, item_id=None):
    if not owner_is_admin(uid):
        raise PermissionError("Mahsulotni faqat admin joylaydi. Reklama bo‘limida anonim yozing.")
    category = data.get("category","phone") if admin else "phone"
    if category not in CATEGORIES: raise ValueError("Bo‘lim noto‘g‘ri")
    name=safe_text(data.get("name",""),80,"Nomi")
    if not name: raise ValueError("Nomi kerak")
    desc=safe_text(data.get("description",""),600,"Tavsif")
    price=integer(data.get("price"),1,10**10,"Narx")
    currency=data.get("currency","UZS")
    if currency not in ("USD","UZS"): raise ValueError("Valyuta noto‘g‘ri")
    stock=-1 if category=="repair" else integer(data.get("stock",1),0,100000,"Ombor")
    image=image_value(data.get("image",""))
    image_back=image_value(data.get("image_back","")) if category=="phone" else ""
    with db() as c:
        if item_id is not None:
            if not admin: raise PermissionError("Admin kerak")
            if not c.execute("SELECT 1 FROM items WHERE id=?",(item_id,)).fetchone(): raise ValueError("Mahsulot topilmadi")
            c.execute("UPDATE items SET category=?,name=?,description=?,price=?,currency=?,stock=?,image=?,image_back=? WHERE id=?",(category,name,desc,price,currency,stock,image,image_back,item_id))
            return item_id
        cur=c.execute("INSERT INTO items(category,name,description,price,currency,stock,image,image_back,source,owner_id,published,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(category,name,desc,price,currency,stock,image,image_back,"shop" if admin else "listing",uid,1 if admin or owner_is_admin(uid) else 0,int(time.time())))
        return cur.lastrowid

def set_price(i,p,currency):
    p=integer(p,1,10**10,"Narx")
    if currency not in ("UZS","USD"): raise ValueError("UZS yoki USD")
    with db() as c:
        if not c.execute("UPDATE items SET price=?,currency=? WHERE id=?",(p,currency,i)).rowcount: raise ValueError("Mahsulot topilmadi")

def set_published(i, value):
    with db() as c:
        if not c.execute("UPDATE items SET published=? WHERE id=?",(int(value),i)).rowcount: raise ValueError("Mahsulot topilmadi")

def create_order(uid, data):
    lines=data.get("items")
    if not isinstance(lines,list) or not 1<=len(lines)<=25: raise ValueError("Savatcha bo‘sh yoki juda katta")
    note=safe_text(data.get("note",""),300,"Izoh")
    request_id=safe_text(data.get("request_id",""),100,"So‘rov ID")
    if not request_id: raise ValueError("So‘rov ID kerak")
    key=f"{uid}:{request_id}"
    quantities={}
    for line in lines:
        if not isinstance(line,dict): raise ValueError("Savatcha noto‘g‘ri")
        i=integer(line.get("id"),1,10**9,"ID"); q=integer(line.get("quantity"),1,20,"Soni")
        quantities[i]=quantities.get(i,0)+q
        if quantities[i]>20: raise ValueError("Bir mahsulotdan eng ko‘pi 20 dona")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        old=c.execute("SELECT id FROM orders WHERE request_id=?",(key,)).fetchone()
        if old: return old["id"],False
        order=c.execute("INSERT INTO orders(user_id,note,request_id,created) VALUES(?,?,?,?)",(uid,note,key,int(time.time()))).lastrowid
        for i,q in quantities.items():
            row=c.execute("SELECT * FROM items WHERE id=? AND published=1",(i,)).fetchone()
            if not row: raise ValueError("Mahsulot endi mavjud emas")
            if "quoted_price" in data and (row["price"]!=data["quoted_price"] or row["currency"]!=data.get("quoted_currency")):raise ValueError("Narx yangilandi. Qayta tasdiqlang.")
            reserved=int(row["stock"]>=0)
            if reserved:
                if row["stock"]<q: raise ValueError(row["name"]+": omborda yetarli emas")
                c.execute("UPDATE items SET stock=stock-? WHERE id=?",(q,i))
            c.execute("INSERT INTO lines VALUES(?,?,?,?,?,?,?,?)",(order,i,row["name"],row["category"],row["price"],row["currency"],q,reserved))
    return order,True

def orders(uid=None):
    with db() as c:
        rows=c.execute("SELECT * FROM orders"+(" WHERE user_id=?" if uid is not None else "")+" ORDER BY id DESC LIMIT 100",(() if uid is None else (uid,))).fetchall()
        result=[]
        for row in rows:
            r=dict(row);r.pop("request_id",None)
            r["lines"]=[dict(x) for x in c.execute("SELECT name,category,price,currency,quantity FROM lines WHERE order_id=?",(r["id"],))]
            result.append(r)
        return result

def set_status(i,status):
    if status not in STATUSES: raise ValueError("Holat noto‘g‘ri")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT * FROM orders WHERE id=?",(i,)).fetchone()
        if not row: raise ValueError("Buyurtma topilmadi")
        if row["status"] in ("cancelled","done") and row["status"]!=status: raise ValueError("Yakunlangan buyurtmani o‘zgartirib bo‘lmaydi")
        if status=="cancelled" and row["status"]!="cancelled":
            for line in c.execute("SELECT * FROM lines WHERE order_id=? AND reserved=1",(i,)):
                c.execute("UPDATE items SET stock=stock+? WHERE id=? AND stock>=0",(line["quantity"],line["item_id"]))
        c.execute("UPDATE orders SET status=? WHERE id=?",(status,i))
        return row["user_id"]

def authenticate(raw):
    if not TOKEN or not raw: raise PermissionError("Mini Appni Telegram bot ichidan oching")
    try:
        pairs=urllib.parse.parse_qsl(raw,keep_blank_values=True,strict_parsing=True)
        values=dict(pairs)
        if len(values)!=len(pairs): raise ValueError()
        received=values.pop("hash")
        check="\n".join(f"{k}={values[k]}" for k in sorted(values))
        secret=hmac.new(b"WebAppData",TOKEN.encode(),hashlib.sha256).digest()
        signature=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature,received): raise ValueError()
        age=time.time()-int(values["auth_date"])
        if not -60<=age<=3600: raise ValueError()
        uid=int(json.loads(values["user"])["id"])
        if uid<=0: raise ValueError()
        return uid
    except (ValueError, KeyError, TypeError, json.JSONDecodeError): raise PermissionError("Telegram tasdiqlovi yaroqsiz. Mini Appni qayta oching")

class TelegramError(Exception):
    def __init__(self, code, retry_after=0):
        self.code = code
        self.retry_after = retry_after
        super().__init__(f"Telegram HTTP {code}")

def telegram(method, data):
    if not TOKEN or DEMO: return None
    request=urllib.request.Request("https://api.telegram.org/bot"+TOKEN+"/"+method,json.dumps(data,ensure_ascii=False).encode(),{"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(request,timeout=45 if method=="getUpdates" else 15) as r:
            response=json.load(r)
    except urllib.error.HTTPError as exc:
        code, retry = exc.code, 0
        try:
            body=json.loads(exc.read(65536))
            params=body.get("parameters", {})
            retry=int(params.get("retry_after",0))
        except (ValueError, TypeError, AttributeError, OSError):
            pass
        finally:
            exc.close()
        raise TelegramError(code, retry) from None
    if not isinstance(response,dict) or not response.get("ok"):
        code=response.get("error_code",0) if isinstance(response,dict) else 0
        raise TelegramError(code)
    return response.get("result")

def connection_error(exc):
    # URL, token, xabar matni yoki raw exception terminalga chiqarilmaydi.
    if isinstance(exc, TelegramError):
        code=exc.code
        if code in (401,404):
            return ("[TOKEN] Telegram tokenni qabul qilmadi. BotFather orqali yangi token oling va python main.py --token-prompt buyrug'ini ishlating.", True, 0)
        if code==403:
            return ("[403] Telegram botga ruxsat bermadi. BotFather sozlamalarini tekshiring.",True,0)
        if code==409:
            return ("[409] Boshqa main.py nusxasi yoki webhook ishlayapti. Eski botni to'xtating, keyin qayta ishga tushiring.",True,0)
        if code==429:
            return ("[429] Telegram vaqtincha so'rovlarni chekladi.",False,max(5,min(exc.retry_after or 10,3600)))
        return (f"[HTTP {code}] Telegram API vaqtincha javob bermadi yoki so'rovni rad etdi.",False,10)
    reason = exc.reason if isinstance(exc,urllib.error.URLError) else exc
    if isinstance(reason,ssl.SSLError):
        return ("[SSL] HTTPS sertifikat tekshiruvi o'tmadi. Windows sana-vaqti, Python va tizim sertifikatlarini tekshiring. SSL himoyasini o'chirmang.",False,15)
    if isinstance(reason,socket.gaierror):
        return ("[DNS] api.telegram.org manzili topilmadi. Internet va DNS sozlamasini tekshiring.",False,10)
    if isinstance(reason,TimeoutError):
        return ("[TIMEOUT] Telegram javobi kechikdi. Internetni tekshiring.",False,10)
    if isinstance(exc,(urllib.error.URLError,OSError)):
        return ("[INTERNET] Telegram serveriga ulanish bo'lmadi. Internet, tarmoq va firewall sozlamalarini tekshiring.",False,10)
    return ("[API] Telegram javobini o'qishda xato: "+type(exc).__name__,False,10)

def configure_token():
    global TOKEN, TOKEN_SOURCE
    if "--token-prompt" in sys.argv or not TOKEN:
        try:
            # Agar yashirin kiritish ishlamasa, token ochiq holda so'ralmaydi.
            with warnings.catch_warnings():
                warnings.simplefilter("error",getpass.GetPassWarning)
                TOKEN = getpass.getpass("BotFather tokenini kiriting (ekranda ko'rinmaydi): ").strip()
            TOKEN_SOURCE = "yashirin terminal"
        except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
            print("\n[TOKEN] Token kiritilmadi. main.py dagi BOT_TOKEN_LOCAL qatorini to'ldiring.")
            return False
    if TOKEN_CONFLICT and TOKEN_SOURCE != "yashirin terminal":
        print("[SOZLAMA] Bir nechta turli token topildi. Tanlangan manba: "+TOKEN_SOURCE+". Zarur bo'lsa --token-prompt ishlating.")
    if not re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}",TOKEN):
        print("[TOKEN] Format noto'g'ri. BotFather tokenini to'liq nusxalang. python main.py --token-prompt")
        return False
    print("[TOKEN] Format to'g'ri. Manba: "+TOKEN_SOURCE+". Telegram bilan tekshirilmoqda...",flush=True)
    return True

def check_telegram():
    try:
        bot=telegram("getMe",{})
        if not isinstance(bot,dict) or not bot.get("is_bot"):
            print("[TOKEN] Bot ma'lumotini olib bo'lmadi.")
            return False
        username=str(bot.get("username",""))
        if username.lower()!=EXPECTED_BOT.lower():
            print("[TOKEN] Bu JS PHONE MARKET botining tokeni emas. @"+EXPECTED_BOT+" uchun token kiriting.")
            return False
        print("[OK] Telegram bilan aloqa bor: @"+EXPECTED_BOT,flush=True)
        info=telegram("getWebhookInfo",{}) or {}
        if info.get("url"):
            print("[WEBHOOK] Bu botda webhook yoqilgan. Eski webhook xizmatini to'xtatib, webhook sozlamasini olib tashlang. So'ng qayta urinib ko'ring.")
            return False
        return True
    except Exception as exc:
        message,_,_=connection_error(exc)
        print(message,flush=True)
        return False

def send(uid,text,keyboard=None):
    data={"chat_id":uid,"text":text[:4000]}
    if keyboard: data["reply_markup"]={"inline_keyboard":keyboard}
    return telegram("sendMessage",data)

def notify(uid,text):
    if not uid or not TOKEN or DEMO: return
    def run():
        try: send(uid,text)
        except Exception: print("Telegram bildirishnomasi yuborilmadi.")
    threading.Thread(target=run,daemon=True).start()

def cb(text,key): return {"text":text,"callback_data":key}
def money(row): return f"{row['price']:,} {row['currency']}".replace(","," ")

# Native Telegram guided UX. No personal contact information is requested.
flows = {}
BACK = [[cb("✖️ Bekor qilish","cancel"),cb("🏠 Bosh menyu","menu")]]
CONDITIONS = {"new":"Yangi","excellent":"A’lo","good":"Yaxshi","used":"Ishlatilgan","repair":"Ta’mir talab"}
def get_item(i,admin=False):
    with db() as c:
        r=c.execute("SELECT * FROM items WHERE id=?"+("" if admin else " AND published=1"),(i,)).fetchone()
        return item_dict(r) if r else None

def send_photo(uid, raw, caption, keyboard=None, filename="photo.jpg"):
    if not TOKEN or DEMO:
        return send(uid,caption,keyboard)
    boundary="jsphone"+secrets.token_hex(12)
    fields={"chat_id":str(uid),"caption":caption[:1000]}
    if keyboard: fields["reply_markup"]=json.dumps({"inline_keyboard":keyboard},ensure_ascii=False)
    parts=[]
    for k,v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts += [f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),raw,b"\r\n",f"--{boundary}--\r\n".encode()]
    try:
        request=urllib.request.Request("https://api.telegram.org/bot"+TOKEN+"/sendPhoto",b"".join(parts),{"Content-Type":"multipart/form-data; boundary="+boundary})
        with urllib.request.urlopen(request,timeout=18) as r:
            if json.load(r).get("ok"): return
    except Exception: pass
    return send(uid,caption,keyboard)

def show_picture(uid,row,text,keys):
    front=row.get("image","")
    back=row.get("image_back","")
    def deliver(value,caption,keyboard=None):
        typ,encoded=value.split(";base64,",1)
        ext=typ.split("/")[-1].replace("jpeg","jpg")
        send_photo(uid,base64.b64decode(encoded),caption,keyboard,"product."+ext)
    try:
        if front and back:
            deliver(front,"📷 1/2 · Telefonning old tomoni")
            deliver(back,"📷 2/2 · Telefonning orqa tomoni")
            return send(uid,text,keys)
        if front:return deliver(front,("📷 Old tomoni\n" if row.get("category")=="phone" else "")+text,keys)
        if back:return deliver(back,"📷 Orqa tomoni\n"+text,keys)
    except Exception: pass
    return send(uid,text,keys)

def download_photo(message):
    photo=message.get("photo",[])
    if not photo: raise ValueError("Rasmni foto sifatida yuboring yoki O‘tkazib yuborish tugmasini bosing.")
    chosen=next((x for x in reversed(photo) if x.get("file_size",0)<=900000),None)
    if not chosen: raise ValueError("Rasm juda katta. Kichikroq rasm yuboring.")
    info=telegram("getFile",{"file_id":chosen["file_id"]}) or {}
    path=info.get("file_path","")
    if not path or info.get("file_size",0)>900000: raise ValueError("Rasmni yuklab bo‘lmadi")
    with urllib.request.urlopen("https://api.telegram.org/file/bot"+TOKEN+"/"+urllib.parse.quote(path,safe="/"),timeout=12) as r:
        raw=r.read(900001)
    if len(raw)>900000: raise ValueError("Rasm hajmi 900 KB dan katta")
    typ="jpeg" if raw.startswith(b"\xff\xd8\xff") else "png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else "webp"
    return image_value("data:image/"+typ+";base64,"+base64.b64encode(raw).decode())

def menu(uid, banner=False):
    flows.pop(uid,None)
    keys=[[cb("📱 Telefon sotib olish","cat:phone"),cb("📣 Oddiy reklama · bepul","sell")],
        [cb("🛠 Ta’mirlash","cat:repair"),cb("🎧 Aksessuarlar","cat:accessory")],
        [cb("🔍 Qidirish","search"),cb("📦 Buyurtmalarim","my")],
        [cb("💬 Anonim yozish","contact"),cb("👤 Profilim","profile")],
        [cb("⭐ VIP · "+money(vip_config()),"vip")]]
    if WEB_URL.startswith("https://"):
        keys.insert(0,[{"text":"🛍 Market V9","web_app":{"url":WEB_URL}}])
    if uid==ADMIN and uid>0: keys.append([cb("👑 ADMIN PANEL","admin")])
    text="✦ JS PHONE MARKET & SERVICE ✦\n━━━━━━━━━━━━━━━━━━\nAssalomu alaykum! 👋\n\nTelefoningiz uchun hamma narsa bir joyda.\n📱 Savdo  •  🛠 Servis  •  🎧 Aksessuar\n\nQuyidagi bo‘limlardan birini tanlang:"
    if banner:
        send_photo(uid,base64.b64decode(BANNER_B64),text,keys,"welcome.png")
    else: send(uid,text,keys)

def show_category(uid,cat,page=0,query=""):
    products=catalog(cat,query)
    if not products: return send(uid,"📭 Hozircha mahsulot topilmadi.",[[cb("🏠 Bosh menyu","menu")]])
    page=max(0,min(page,(len(products)-1)//7))
    subset=products[page*7:page*7+7]
    keys=[[cb(f"{'⭐ VIP · ' if r.get('vip_active') else ''}{r['name'][:42]} · {money(r)}",f"item:{r['id']}")] for r in subset]
    nav=[]
    if not query:
        if page>0: nav.append(cb("◀️ Oldingi",f"cat:{cat}:{page-1}"))
        if (page+1)*7<len(products): nav.append(cb("Keyingi ▶️",f"cat:{cat}:{page+1}"))
    if nav: keys.append(nav)
    keys.append([cb("🏠 Bosh menyu","menu")])
    send(uid,f"{CATEGORIES.get(cat,'🔍 Qidiruv natijasi')}\n━━━━━━━━━━━━━━━━━━\n{len(products)} ta mahsulot\nKerakli mahsulotni tanlang:",keys)

def admin_menu(uid):
    if uid!=ADMIN or uid<=0: return send(uid,"Bu bo‘lim faqat admin uchun.",[[cb("🏠 Bosh menyu","menu")]])
    flows.pop(uid,None)
    with db() as c:
        stats=[c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0] for table in ("users","items","orders","tickets")]
    send(uid,f"👑 JS PHONE | BOSHQARUV\n━━━━━━━━━━━━━━━━━━\n👥 Foydalanuvchilar: {stats[0]}\n📦 Mahsulotlar: {stats[1]}\n🛒 Buyurtmalar: {stats[2]}\n💬 Murojaatlar: {stats[3]}\n\nKerakli amalni tanlang:",[
        [cb("➕ Mahsulot qo‘shish","a:add"),cb("💰 Narx / ombor","a:items:0")],
        [cb("⏳ E’lonlarni tasdiqlash","a:pending:0"),cb("📦 Buyurtmalar","a:orders:0")],
        [cb("💬 Murojaatlar","a:tickets:0"),cb("⭐ VIP reklama","a:vip")],
        [cb("🏠 Bosh menyu","menu")]])

def vip_config():
    with db() as c:return dict(c.execute("SELECT price,currency,days FROM vip_settings WHERE id=1").fetchone())

def save_vip_config(data):
    price=integer(data.get("price"),0,10**10,"Narx")
    days=integer(data.get("days"),1,30,"Muddat")
    currency=data.get("currency","UZS")
    if currency not in ("USD","UZS"):raise ValueError("Valyuta noto‘g‘ri")
    with db() as c:c.execute("UPDATE vip_settings SET price=?,currency=?,days=? WHERE id=1",(price,currency,days))

def request_vip(uid,item_id):
    now=int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT * FROM items WHERE id=? AND owner_id=? AND source='listing' AND category='phone' AND published=1 AND stock>0",(item_id,uid)).fetchone()
        if not row:raise ValueError("Faqat o‘zingizning tasdiqlangan, mavjud telefon e’loningiz uchun VIP so‘rang.")
        if row["vip_until"]>now:raise ValueError("E’loningiz allaqachon VIP.")
        config=c.execute("SELECT * FROM vip_settings WHERE id=1").fetchone()
        if not config["price"]:raise ValueError("VIP tarifi hozircha sozlanmagan.")
        pending=c.execute("SELECT id FROM vip_requests WHERE item_id=? AND status='pending'",(item_id,)).fetchone()
        if pending:return pending["id"],False
        i=c.execute("INSERT INTO vip_requests(item_id,user_id,price,currency,days,created,status) VALUES(?,?,?,?,?,?, 'pending')",(item_id,uid,config["price"],config["currency"],config["days"],now)).lastrowid
        return i,True

def vip_requests(uid=None):
    with db() as c:
        return [dict(r) for r in c.execute("SELECT v.id,v.item_id,v.price,v.currency,v.days,v.created,v.status,i.name FROM vip_requests v JOIN items i ON i.id=v.item_id"+(" WHERE v.user_id=?" if uid is not None else "")+" ORDER BY v.id DESC LIMIT 100",(() if uid is None else (uid,)))]

def decide_vip(i,action):
    if action not in ("active","rejected"):raise ValueError("Holat noto‘g‘ri")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        r=c.execute("SELECT * FROM vip_requests WHERE id=?",(i,)).fetchone()
        if not r or r["status"]!="pending":raise ValueError("So‘rov mavjud emas yoki hal qilingan.")
        if action=="active":
            item=c.execute("SELECT * FROM items WHERE id=? AND published=1 AND stock>0 AND source='listing'",(r["item_id"],)).fetchone()
            if not item:raise ValueError("E’lon hozir faol emas.")
            until=max(int(time.time()),item["vip_until"])+r["days"]*86400
            c.execute("UPDATE items SET vip_until=? WHERE id=?",(until,r["item_id"]))
        c.execute("UPDATE vip_requests SET status=? WHERE id=?",(action,i))
        return r["user_id"]

REPAIR_OPTIONS = {"screen":"Ekran singan", "battery":"Batareya tez tugaydi",
                  "charge":"Zaryad olmaydi", "power":"Yoqilmaydi", "other":"Boshqa muammo"}

def inquiry(uid, label):
    begin_flow(uid, "support", topic=label)
    text = ("Telefon modeli va muammoni qisqacha yozing." if label.startswith("Ta’mir")
            else "Telefon modeli, holati va sotuv narxini yozing.")
    return prompt(uid, "support", label+"\n"+text+"\nAdmin murojaat raqami orqali javob beradi. Ism va raqam yozish shart emas.")

def vip_menu(uid):
    cfg = vip_config()
    if not cfg["price"]: return send(uid, "VIP reklama vaqtincha yopiq.")
    return inquiry(uid, "VIP reklama · "+money(cfg)+" · "+str(cfg["days"])+" kun")

def mark_vip(uid, item_id, enabled):
    if not owner_is_admin(uid): raise PermissionError("Faqat admin uchun")
    with db() as c:
        row=c.execute("SELECT published,stock FROM items WHERE id=?", (item_id,)).fetchone()
        if not row: raise ValueError("Mahsulot topilmadi")
        if enabled and (not row["published"] or row["stock"]==0): raise ValueError("Avval mahsulotni faol va mavjud qiling.")
        cfg=c.execute("SELECT price,days FROM vip_settings WHERE id=1").fetchone()
        if enabled and not cfg["price"]: raise ValueError("VIP tarifi yopiq.")
        expiry=int(time.time())+86400*cfg["days"] if enabled else 0
        c.execute("UPDATE items SET vip_until=? WHERE id=?", (expiry,item_id))

def vip_admin(uid):
    if uid!=ADMIN or uid<=0:return
    config=vip_config();rows=vip_requests()
    keys=[[cb("⚙️ VIP tarifini sozlash","a:vipconfig")]]
    for r in rows[:35]:
        if r["status"]=="pending":keys.append([cb(f"#{r['id']} {r['name'][:32]} · {money(r)}",f"a:vipreq:{r['id']}")])
    keys.append([cb("👑 Admin panel","admin")])
    send(uid,f"⭐ VIP BOSHQARUV\nTarif: {money(config) if config['price'] else 'Belgilanmagan'}\nMuddat: {config['days']} kun\nKutilayotgan so‘rovlar: {sum(r['status']=='pending' for r in rows)}",keys)

def begin_flow(uid,kind,**data):
    flows[uid]={"kind":kind,"step":"","data":data,"nonce":secrets.token_hex(5)}
    return flows[uid]

def prompt(uid,step,text,keys=None):
    f=flows.get(uid)
    if not f: return
    f["step"]=step
    send(uid,text,(keys or [])+BACK)

def item_preview(uid):
    f=flows[uid];d=f["data"]
    text=f"📋 TEKSHIRUV\n━━━━━━━━━━━━━━━━━━\n📱 {d['name']}\n💵 {money(d)}\n📝 {d['description']}\n📦 Soni: {d['stock'] if d['stock']>=0 else 'Xizmat'}\n\n{'E’lon admin tekshiruvidan keyin chiqadi.' if f['kind']=='sell' and not owner_is_admin(uid) else 'Mahsulot darhol katalogga qo‘shiladi.'}"
    f["step"]="confirm"
    show_picture(uid,d,text,[[cb("✅ Tasdiqlash","ok:"+f["nonce"])]]+BACK)

def order_preview(uid):
    f=flows[uid];d=f["data"];row=get_item(d["id"])
    if not row: return menu(uid)
    d["quoted_price"]=row["price"];d["quoted_currency"]=row["currency"]
    text=f"🧾 BUYURTMA TEKSHIRUVI\n━━━━━━━━━━━━━━━━━━\n{row['name']} × {d['qty']}\n💵 Jami: {money({'price':row['price']*d['qty'],'currency':row['currency']})}\n📝 {d.get('note') or 'Izoh yo‘q'}\n\nTo‘lov olinmaydi. Servisning yakuniy narxi alohida tasdiqlanadi."
    f["step"]="confirm"
    send(uid,text,[[cb("✅ So‘rovni yuborish","ok:"+f["nonce"])]]+BACK)

def after_currency(uid,currency):
    f=flows[uid];d=f["data"];d["currency"]=currency
    if f["kind"]=="vipconfig":
        return prompt(uid,"vipdays","VIP necha kun amal qilsin? 1–30 kun.")
    if f["kind"]=="price":
        f["step"]="confirm"
        return send(uid,f"💰 Yangi narx: {money(d)}\nSaqlaymizmi?",[[cb("✅ Saqlash","ok:"+f["nonce"])]]+BACK)
    if f["kind"]=="add" and d["category"]!="repair":
        return prompt(uid,"stock","4/6 · Omborda nechta dona?\nMasalan: 5")
    d["stock"]=-1 if d.get("category")=="repair" else 1
    prompt(uid,"desc","📝 Qo‘shimcha tavsif yozing.\nKafolat, holat yoki xususiyatlar. Shaxsiy raqam yoki manzil yozmang.",[[cb("⏭ O‘tkazib yuborish","skip:desc")]])

def ask_photo(uid):
    d=flows[uid]["data"]
    if d.get("category")=="phone":
        prompt(uid,"photo","📷 1/2 · Telefonning OLD TOMONI rasmini yuboring.\nEkrani ko‘rinib tursin. Shaxsiy ma’lumot yoki bildirishnomalar ko‘rinmasin.",[[cb("⏭ Old rasmsiz davom etish","skip:photo")]])
    else:
        prompt(uid,"photo","📷 Mahsulot rasmini yuboring.",[[cb("⏭ Rasmsiz davom etish","skip:photo")]])

def finish_photo(uid):
    f=flows[uid]
    if f["step"]=="photo" and f["data"].get("category")=="phone":
        return prompt(uid,"photo_back","📷 2/2 · Telefonning ORQA TOMONI rasmini yuboring.\nKorpusi va kamerasi ko‘rinib tursin.",[[cb("⏭ Orqa rasmsiz davom etish","skip:photo_back")]])
    item_preview(uid)

def handle_flow_message(uid,message):
    f=flows.get(uid)
    if not f:return False
    kind,step,d=f["kind"],f["step"],f["data"]
    if kind in ("add","price","stock","reply","vipconfig") and uid!=ADMIN:
        flows.pop(uid,None);return True
    text=message.get("text","").strip()
    try:
        if step in ("photo","photo_back"):
            if not message.get("photo"): raise ValueError("Rasm yuboring yoki O‘tkazib yuborish tugmasini bosing.")
            d["image_back" if step=="photo_back" else "image"]=download_photo(message);finish_photo(uid)
        elif step=="name":
            d["name"]=safe_text(text,80,"Nomi")
            if not d["name"]:raise ValueError("Nomini yozing.")
            if kind=="sell": prompt(uid,"memory","2/6 · Xotirasi qancha?",[[cb("64 GB","memory:64"),cb("128 GB","memory:128")],[cb("256 GB","memory:256"),cb("512 GB","memory:512")],[cb("1 TB","memory:1024")]])
            else: prompt(uid,"price","2/6 · Narxni faqat son bilan kiriting.\nMasalan: 300 yoki 150000")
        elif step=="memory":
            d["memory"]=safe_text(text,30,"Xotira")
            if not d["memory"]: raise ValueError("Xotirani yozing yoki tugmani tanlang.")
            prompt(uid,"condition","3/6 · Telefonning holatini tanlang.",[[cb(v,"condition:"+k)] for k,v in CONDITIONS.items()])
        elif step=="condition":
            raise ValueError("Holatni tugmalardan tanlang.")
        elif step=="price":
            d["price"]=integer(text,0 if kind=="vipconfig" else 1,10**10,"Narx")
            prompt(uid,"currency","💱 Valyutani tanlang.",[[cb("🇺🇿 So‘m (UZS)","currency:UZS"),cb("💵 Dollar (USD)","currency:USD")]])
        elif step=="vipdays":
            d["days"]=integer(text,1,30,"Muddat")
            f["step"]="confirm";send(uid,f"⭐ VIP: {money(d)} / {d['days']} kun. Saqlaymizmi?",[[cb("✅ Saqlash","ok:"+f["nonce"])]]+BACK)
        elif step=="stock":
            d["stock"]=integer(text,0,100000,"Ombor")
            if kind=="stock":
                f["step"]="confirm";send(uid,f"Yangi ombor: {d['stock']} dona. Saqlaymizmi?",[[cb("✅ Saqlash","ok:"+f["nonce"])]]+BACK)
            else: prompt(uid,"desc","5/6 · Tavsif yozing.",[[cb("⏭ O‘tkazib yuborish","skip:desc")]])
        elif step=="desc":
            extra=safe_text(text,450,"Tavsif")
            d["description"]=((f"Xotira: {d['memory']} · Holati: {d['condition']}\n") if kind=="sell" else "")+extra
            ask_photo(uid)
        elif step=="qty":
            d["qty"]=integer(text,1,20,"Soni")
            prompt(uid,"note","📝 Izoh yozing yoki o‘tkazib yuboring. Shaxsiy raqam yoki manzil yozmang.",[[cb("⏭ Izohsiz davom etish","skip:note")]])
        elif step=="model":
            d["model"]=safe_text(text,80,"Model")
            if not d["model"]: raise ValueError("Telefon modelini yozing")
            prompt(uid,"issue","2/2 · Telefonning muammosini qisqacha yozing. Parol yoki shaxsiy ma’lumot yubormang.")
        elif step=="issue":
            issue=safe_text(text,200,"Nosozlik")
            if not issue:raise ValueError("Muammoni yozing")
            d["note"]="Model: "+d["model"]+" · Nosozlik: "+issue
            order_preview(uid)
        elif step=="note":
            d["note"]=safe_text(text,300,"Izoh");order_preview(uid)
        elif step=="search":
            query=safe_text(text,80,"Qidiruv")
            if not query:raise ValueError("Qidiruv matnini yozing")
            flows.pop(uid,None);show_category(uid,"",query=query)
        elif step=="support":
            msg=safe_text(text,300,"Xabar")
            if not msg:raise ValueError("Xabar yozing")
            if d.get("topic"): msg=d["topic"]+" · "+msg
            if d.get("item_id"):msg=("E’lon #"+str(d["item_id"])+" · "+d["item_name"]+"\n"+msg)[:450]
            with db() as c:i=c.execute("INSERT INTO tickets(user_id,message,created) VALUES(?,?,?)",(uid,msg,int(time.time()))).lastrowid
            flows.pop(uid,None);notify(ADMIN,f"💬 Yangi murojaat #{i}. Admin panelni oching.")
            send(uid,f"✅ Murojaat #{i} qabul qilindi.",[[cb("🏠 Menyu","menu")]])
        elif step=="reply":
            d["reply"]=safe_text(text,300,"Javob")
            if not d["reply"]:raise ValueError("Javob yozing")
            f["step"]="confirm";send(uid,"Javobni yuboramizmi?\n"+d["reply"],[[cb("✅ Tasdiqlash","ok:"+f["nonce"])]]+BACK)
        else:send(uid,"Quyidagi tugmalardan foydalaning.",BACK)
    except ValueError as e:send(uid,"⚠️ "+str(e)[:200],BACK)
    except OSError:send(uid,"⚠️ Rasmni yuklab bo‘lmadi. Qayta yuboring yoki o‘tkazib yuboring.",BACK)
    return True

def confirm_flow(uid,nonce):
    f=flows.get(uid)
    if not f or f["step"]!="confirm" or nonce!=f["nonce"]:return send(uid,"Bu so‘rov eskirgan. Bosh menyudan boshlang.",[[cb("🏠 Menyu","menu")]])
    kind,d=f["kind"],f["data"]
    if kind in ("add","price","stock","reply","vipconfig") and uid!=ADMIN:return
    try:
        if kind in ("sell","add"):
            i=save_item(d,uid,kind=="add")
            if kind=="sell" and not owner_is_admin(uid):notify(ADMIN,f"📱 Yangi e’lon #{i}. Tasdiqlash kerak.")
            text=f"✅ #{i} "+("E’lon tasdiq kutmoqda. Tasdiqlangach Mini App → E’lonlar bo‘limida chiqadi." if kind=="sell" and not owner_is_admin(uid) else "E’lon joylandi! Mini App → Telefonlar / E’lonlar bo‘limida chiqadi.")
        elif kind=="vipconfig":
            save_vip_config(d);text="✅ VIP tarifi saqlandi."
        elif kind=="price":
            set_price(d["id"],d["price"],d["currency"]);text="✅ Narx bot va Mini Appda yangilandi."
        elif kind=="stock":
            with db() as c:c.execute("UPDATE items SET stock=? WHERE id=? AND category!='repair'",(d["stock"],d["id"]))
            text="✅ Ombor yangilandi."
        elif kind=="order":
            current=get_item(d["id"])
            if not current:raise ValueError("Mahsulot mavjud emas")
            if current["price"]!=d["quoted_price"] or current["currency"]!=d["quoted_currency"]:
                send(uid,"Narx yangilangan. Yangi summani tasdiqlang.")
                f["nonce"]=secrets.token_hex(5)
                return order_preview(uid)
            i,new=create_order(uid,{"items":[{"id":d["id"],"quantity":d["qty"]}],"note":d.get("note",""),"request_id":"guided_"+nonce,"quoted_price":d["quoted_price"],"quoted_currency":d["quoted_currency"]})
            if new:notify(ADMIN,f"📦 Yangi buyurtma #{i}. Admin panelni oching.")
            text=f"✅ Buyurtma #{i} qabul qilindi. To‘lov olinmagan."
        elif kind=="reply":
            with db() as c:
                row=c.execute("SELECT user_id FROM tickets WHERE id=?",(d["id"],)).fetchone()
                if not row:raise ValueError("Murojaat topilmadi")
                c.execute("UPDATE tickets SET status='answered' WHERE id=?",(d["id"],))
            notify(row["user_id"],f"JS PHONE · Murojaat #{d['id']}\n{d['reply']}");text="✅ Javob saqlandi."
        else:return
        flows.pop(uid,None)
        send(uid,text,[[cb("👑 Admin panel","admin")]] if kind in ("add","price","stock","reply","vipconfig") else [[cb("🏠 Bosh menyu","menu"),cb("📦 Buyurtmalarim","my")]])
    except (ValueError,PermissionError) as e:send(uid,"⚠️ "+str(e),BACK)

def admin_list(uid,kind,page=0):
    if uid!=ADMIN or uid<=0:return
    if kind in ("items","pending"):
        rows=catalog(admin=True)
        if kind=="pending":rows=[x for x in rows if not x["published"]]
        prefix="a:item:";label=lambda x:f"#{x['id']} {x['name'][:32]} · {money(x)}"
    elif kind=="orders":
        rows=orders();prefix="a:order:";label=lambda x:f"#{x['id']} · {STATUSES[x['status']]}"
    else:
        with db() as c:rows=[dict(r) for r in c.execute("SELECT id,message,status,created FROM tickets ORDER BY id DESC LIMIT 100")]
        prefix="a:ticket:";label=lambda x:f"#{x['id']} · {x['message'][:35]}"
    page=max(0,min(page,max(0,(len(rows)-1)//7)));keys=[[cb(label(x),prefix+str(x["id"]))] for x in rows[page*7:page*7+7]]
    nav=[]
    if page:nav.append(cb("◀️",f"a:{kind}:{page-1}"))
    if (page+1)*7<len(rows):nav.append(cb("▶️",f"a:{kind}:{page+1}"))
    if nav:keys.append(nav)
    keys.append([cb("👑 Admin panel","admin")])
    send(uid,f"👑 BOSHQARUV\n━━━━━━━━━━━━━━━━━━\n{len(rows)} ta yozuv",keys)

def admin_action(uid,key):
    if uid!=ADMIN or uid<=0:return send(uid,"Faqat admin uchun.")
    parts=key.split(":");action=parts[1]
    if action=="vip":return vip_admin(uid)
    if action=="vipconfig":
        begin_flow(uid,"vipconfig");return prompt(uid,"price","⭐ VIP narxini kiriting (0 — vaqtincha o‘chirish).")
    if action=="vipreq":
        i=int(parts[2]);r=next((x for x in vip_requests() if x["id"]==i),None)
        if not r:return vip_admin(uid)
        keys=[[cb("✅ Tasdiqlangan to‘lov — VIPni yoqish",f"a:vipact:{i}:active"),cb("❌ Rad etish",f"a:vipact:{i}:rejected")]] if r["status"]=="pending" else []
        return send(uid,f"⭐ VIP #{i}\n{r['name']}\n{money(r)} · {r['days']} kun\nHolat: {r['status']}\nFaqat qonuniy to‘lov tasdiqlangandan keyin faollashtiring. Bot to‘lovni tekshirmaydi.",keys+[[cb("⬅️ VIP","a:vip")]])
    if action=="vipact":
        i=int(parts[2]);customer=decide_vip(i,parts[3]);notify(customer,f"VIP so‘rov #{i}: "+("Faollashtirildi" if parts[3]=="active" else "Rad etildi"));return vip_admin(uid)
    if action=="add":
        begin_flow(uid,"add")
        return prompt(uid,"category","1/6 · Mahsulot bo‘limini tanlang.",[[cb(v,"acat:"+k)] for k,v in CATEGORIES.items()])
    if action in ("items","pending","orders","tickets"):return admin_list(uid,action,int(parts[2]))
    i=int(parts[2])
    if action=="item":
        row=get_item(i,True)
        if not row:return admin_menu(uid)
        keys=[[cb("💰 Narxni o‘zgartirish",f"a:price:{i}")]]
        keys.append([cb("VIPni tugatish" if row["vip_active"] else "⭐ To‘lov tasdiqlandi · VIP yoqish",f"a:markvip:{i}:{0 if row['vip_active'] else 1}")])
        if row["category"]!="repair":keys.append([cb("📦 Ombor soni",f"a:stock:{i}")])
        keys.append([cb("🙈 Yashirish" if row["published"] else "✅ Tasdiqlash",f"a:pub:{i}:{0 if row['published'] else 1}")]);keys.append([cb("👑 Admin panel","admin")])
        return show_picture(uid,row,f"#{i} · {row['name']}\n{money(row)}\n{row['description']}\nHolat: {'Faol' if row['published'] else 'Yashirin'}",keys)
    if action=="markvip":
        mark_vip(uid,i,parts[3]=="1");return admin_action(uid,f"a:item:{i}")
    if action=="price":
        if not get_item(i,True):return admin_menu(uid)
        begin_flow(uid,"price",id=i);return prompt(uid,"price","💰 Yangi narxni faqat son bilan yozing.")
    if action=="stock":
        row=get_item(i,True)
        if not row or row["category"]=="repair":return admin_menu(uid)
        begin_flow(uid,"stock",id=i);return prompt(uid,"stock","📦 Yangi ombor sonini yozing.")
    if action=="pub":
        set_published(i,parts[3]=="1");send(uid,"✅ Holat yangilandi.");return admin_action(uid,f"a:item:{i}")
    if action=="order":
        row=next((o for o in orders() if o["id"]==i),None)
        if not row:return admin_menu(uid)
        lines="\n".join(f"• {l['name']} × {l['quantity']} · {money(l)}" for l in row["lines"])
        keys=[] if row["status"] in ("done","cancelled") else [[cb(v,f"a:status:{i}:{k}")] for k,v in STATUSES.items() if k!=row["status"]]
        return send(uid,f"📦 BUYURTMA #{i}\n{STATUSES[row['status']]}\n{lines}\nIzoh: {row['note'] or '—'}",keys+[[cb("👑 Admin panel","admin")]])
    if action=="status":
        customer=set_status(i,parts[3]);notify(customer,f"Buyurtma #{i}: {STATUSES[parts[3]]}");return admin_action(uid,f"a:order:{i}")
    if action=="ticket":
        with db() as c:row=c.execute("SELECT * FROM tickets WHERE id=?",(i,)).fetchone()
        if not row:return admin_menu(uid)
        return send(uid,f"💬 Murojaat #{i}\n{row['message']}",[[cb("✍️ Javob yozish",f"a:reply:{i}")],[cb("👑 Admin panel","admin")]])
    if action=="reply":
        begin_flow(uid,"reply",id=i);return prompt(uid,"reply","✍️ Javob matnini yozing.")

def bot_callback(q):
    if q.get("message",{}).get("chat",{}).get("type")!="private":return
    uid=q["from"]["id"];register(uid);key=q.get("data","")
    try:telegram("answerCallbackQuery",{"callback_query_id":q["id"]})
    except Exception:pass
    try:
        if key in ("menu","cancel"):return menu(uid)
        if key=="admin":return admin_menu(uid)
        if key.startswith("a:"):return admin_action(uid,key)
        if key=="vip":return vip_menu(uid)
        if key.startswith(("vip:item:", "vip:request:")):return vip_menu(uid)
        if key=="sell":return inquiry(uid,"Oddiy reklama · bepul")
        if key=="cat:repair":
            return send(uid,"Telefoningizga nima bo‘ldi?",[[cb(v,"repair:"+k)] for k,v in REPAIR_OPTIONS.items()]+[[cb("Xizmat narxlari","repairs:list")],[cb("🏠 Menyu","menu")]])
        if key=="repairs:list":return show_category(uid,"repair")
        if key.startswith("repair:") and key[7:] in REPAIR_OPTIONS:
            return inquiry(uid,"Ta’mir · "+REPAIR_OPTIONS[key[7:]])
        if key=="search":
            begin_flow(uid,"search");return prompt(uid,"search","🔍 Model yoki mahsulot nomini yozing.")
        if key.startswith("contact:item:"):
            row=get_item(int(key.split(":")[2]))
            if not row:return send(uid,"E’lon topilmadi.")
            begin_flow(uid,"support",item_id=row["id"],item_name=row["name"])
            return prompt(uid,"support",f"💬 {row['name']} · #{row['id']}\nSavolingizni yozing. Operator bot orqali javob beradi."+business_contact_text())
        if key=="contact":
            begin_flow(uid,"support");return prompt(uid,"support","💬 BOG‘LANISH\n━━━━━━━━━━━━━━━━━━\nSavolingizni yozing. Admin bot orqali javob beradi.\nShaxsiy raqam yoki manzil yubormang."+business_contact_text())
        if key=="profile":
            flows.pop(uid,None)
            return send(uid,f"👤 MENING PROFILIM\n━━━━━━━━━━━━━━━━━━\n📦 Buyurtmalar: {len(orders(uid))}\nTelegram orqali tasdiqlangan profil.",[[cb("📦 Buyurtmalarim","my"),cb("🏠 Menyu","menu")]])
        if key=="my":
            flows.pop(uid,None)
            rows=orders(uid)
            return send(uid,"📦 BUYURTMALARIM\n━━━━━━━━━━━━━━━━━━\n"+("\n".join(f"#{o['id']} · {STATUSES[o['status']]}\n"+", ".join(l["name"] for l in o["lines"]) for o in rows[:12]) or "Buyurtma yo‘q."),[[cb("🏠 Menyu","menu")]])
        if key.startswith("cat:"):
            flows.pop(uid,None);parts=key.split(":")
            if parts[1] in CATEGORIES:return show_category(uid,parts[1],int(parts[2]) if len(parts)>2 else 0)
        if key.startswith("item:"):
            row=get_item(int(key.split(":")[1]))
            if not row:return send(uid,"Mahsulot topilmadi.",[[cb("🏠 Menyu","menu")]])
            text=f"{'⭐ VIP REKLAMA · ' if row.get('vip_active') else ''}{CATEGORIES[row['category']]}\n━━━━━━━━━━━━━━━━━━\n{row['name']}\n💵 {money(row)}\n📝 {row['description']}\n"+("🛠 Narx modelga qarab tasdiqlanadi." if row["category"]=="repair" else f"📦 Omborda: {row['stock']} dona")
            keys=[] if row["stock"]==0 else [[cb("🛠 Ta’mirlashga yozilish" if row["category"]=="repair" else "🛒 Buyurtma berish",f"order:{row['id']}")]]
            return show_picture(uid,row,text,keys+[[cb("💬 E’lon bo‘yicha bog‘lanish",f"contact:item:{row['id']}")],[cb("⬅️ Katalog","cat:"+row["category"]),cb("🏠 Menyu","menu")]])
        if key.startswith("order:"):
            row=get_item(int(key.split(":")[1]))
            if not row or row["stock"]==0:return send(uid,"Mahsulot hozir mavjud emas.")
            begin_flow(uid,"order",id=row["id"],qty=1)
            if row["category"]=="repair":return prompt(uid,"model","1/2 · Telefoningiz modelini yozing.\nMasalan: Samsung Galaxy A54")
            return prompt(uid,"qty","1/2 · Nechta dona kerak?",[[cb(str(n),"qty:"+str(n)) for n in range(1,min(row["stock"],5)+1)]])
        f=flows.get(uid)
        if not f:return send(uid,"Avval bosh menyudan bo‘limni tanlang.",[[cb("🏠 Menyu","menu")]])
        kind,step,d=f["kind"],f["step"],f["data"]
        if kind in ("add","price","stock","reply","vipconfig") and uid!=ADMIN:return
        if key.startswith("ok:"):return confirm_flow(uid,key.split(":")[1])
        if key.startswith("acat:") and kind=="add" and step=="category":
            cat=key.split(":")[1]
            if cat in CATEGORIES:d["category"]=cat;return prompt(uid,"name","1/6 · Mahsulot nomini yozing.")
        if key.startswith("memory:") and step=="memory":
            x=key.split(":")[1]
            if x in ("64","128","256","512","1024"):
                d["memory"]="1 TB" if x=="1024" else x+" GB"
                return prompt(uid,"condition","3/6 · Holatini tanlang.",[[cb(v,"condition:"+k)] for k,v in CONDITIONS.items()])
        if key.startswith("condition:") and step=="condition":
            if key.split(":")[1] in CONDITIONS:
                d["condition"]=CONDITIONS[key.split(":")[1]];return prompt(uid,"price","4/6 · Narxni faqat son bilan yozing.")
        if key.startswith("currency:") and step=="currency":
            currency=key.split(":")[1]
            if currency in ("USD","UZS"):return after_currency(uid,currency)
        if key.startswith("qty:") and step=="qty":
            d["qty"]=integer(key.split(":")[1],1,20,"Soni");return prompt(uid,"note","2/2 · Izoh yozing.",[[cb("⏭ Izohsiz davom etish","skip:note")]])
        if key=="skip:desc" and step=="desc":
            d["description"]=f"Xotira: {d['memory']} · Holati: {d['condition']}" if kind=="sell" else ""
            return ask_photo(uid)
        if key=="skip:photo" and step=="photo":d["image"]="";return finish_photo(uid)
        if key=="skip:photo_back" and step=="photo_back":d["image_back"]="";return finish_photo(uid)
        if key=="skip:note" and step=="note":d["note"]="";return order_preview(uid)
        send(uid,"Bu tugma eski. Joriy savolga javob bering.",BACK)
    except (ValueError,PermissionError,IndexError):send(uid,"⚠️ Amalni bajarib bo‘lmadi. Qayta urinib ko‘ring.",[[cb("🏠 Menyu","menu")]])

def bot_message(message):
    if message.get("chat",{}).get("type")!="private": return
    uid=message["from"]["id"];register(uid)
    text=message.get("text","").strip()
    if text in ("/start","/menu","/cancel"):
        return menu(uid,banner=text=="/start")
    if uid in flows and not text.startswith("/"):
        return handle_flow_message(uid,message)
    if not text: return
    command,*args=text.split();command=command.split("@")[0]
    if command in ("/start","/menu"): menu(uid)
    elif command=="/id": send(uid,f"Telegram ID: {uid}")
    elif command=="/admin" and uid==ADMIN: admin_menu(uid)
    elif uid==ADMIN and command in ("/price","/items","/orders","/status","/approve","/hide","/add","/reply"):
        try:
            if command=="/price" and len(args)==3: set_price(int(args[0]),args[1],args[2].upper());send(uid,"✅ Narx yangilandi.")
            elif command=="/add":
                parts=[x.strip() for x in text[len(command):].split("|",5)]
                if len(parts)!=6: raise ValueError("Format")
                cat,name,price,currency,stock,desc=parts
                i=save_item({"category":cat,"name":name,"description":desc,"price":price,"currency":currency.upper(),"stock":stock},uid,True)
                send(uid,f"✅ Mahsulot #{i} qo‘shildi.")
            elif command=="/reply" and len(args)>=2:
                i=int(args[0]);reply=text.split(None,2)[2][:300]
                with db() as c:
                    row=c.execute("SELECT user_id FROM tickets WHERE id=?",(i,)).fetchone()
                    if not row: raise ValueError("Murojaat topilmadi")
                    c.execute("UPDATE tickets SET status='answered' WHERE id=?",(i,))
                notify(row["user_id"],f"Murojaat #{i}: {reply}");send(uid,"✅ Javob saqlandi.")
            elif command=="/items": send(uid,"\n".join(f"#{r['id']} {r['name']} — {money(r)} {'✅' if r['published'] else '⏳'}" for r in catalog(admin=True)[:40]) or "Katalog bo‘sh")
            elif command=="/orders": send(uid,"\n".join(f"#{r['id']} {STATUSES[r['status']]} · "+", ".join(l["name"] for l in r["lines"]) for r in orders()[:20]) or "Buyurtma yo‘q")
            elif command=="/status" and len(args)==2: customer=set_status(int(args[0]),args[1]);notify(customer,f"Buyurtma #{args[0]}: {STATUSES[args[1]]}");send(uid,"✅ Holat yangilandi.")
            elif command in ("/approve","/hide") and len(args)==1: set_published(int(args[0]),command=="/approve");send(uid,"✅ Yangilandi")
            else: admin_menu(uid)
        except (ValueError,PermissionError): send(uid,"Buyruq yoki ID noto‘g‘ri. /admin")
    elif command=="/sell":return inquiry(uid,"Oddiy reklama · bepul")
    elif command=="/vip":return vip_menu(uid)
    elif command=="/support":
        msg=text[len(command):].strip()
        if not msg:
            begin_flow(uid,"support")
            return prompt(uid,"support","Murojaatingizni yozing. Shaxsiy raqam yoki manzil yubormang.")
        msg=msg[:300]
        with db() as c: tid=c.execute("INSERT INTO tickets(user_id,message,created) VALUES(?,?,?)",(uid,msg,int(time.time()))).lastrowid
        notify(ADMIN,f"💬 Yangi murojaat #{tid}. Admin panelni oching.")
        send(uid,f"Murojaat #{tid} qabul qilindi.")
    else: menu(uid)


def polling():
    offset=0
    failed=False
    print("[BOT] Xabarlar qabul qilinmoqda. Telegramda /start yuboring.",flush=True)
    while True:
        try:
            updates=telegram("getUpdates",{"offset":offset,"timeout":30,"allowed_updates":["message","callback_query"]}) or []
            if failed:
                print("[OK] Telegram bilan aloqa tiklandi.",flush=True)
                failed=False
            for u in updates:
                try:
                    if "message" in u: bot_message(u["message"])
                    elif "callback_query" in u: bot_callback(u["callback_query"])
                except Exception:
                    print("[BOT] Xabarni ishlashda xato. /start orqali qayta urinib ko'ring.",flush=True)
                offset=u["update_id"]+1
        except Exception as exc:
            message,fatal,delay=connection_error(exc)
            print(message,flush=True)
            if fatal:
                print("[BOT] Xabarlar qabuli to'xtatildi. Ctrl+C bosing va muammoni tuzatib qayta ishga tushiring.",flush=True)
                return
            failed=True
            print(f"[BOT] {delay} soniyadan keyin qayta urinish.",flush=True)
            time.sleep(delay)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args):
        # Avoid logging Telegram authentication and submitted personal data.
        pass
    def cors(self):
        origin=self.headers.get("Origin","")
        self.send_header("Vary","Origin")
        if not DEMO and FRONTEND_ORIGIN and origin==FRONTEND_ORIGIN:
            self.send_header("Access-Control-Allow-Origin",origin)
    def do_OPTIONS(self):
        if DEMO or not FRONTEND_ORIGIN or self.headers.get("Origin")!=FRONTEND_ORIGIN:
            return self.respond({"error":"Origin ruxsat etilmagan"},403)
        self.send_response(204)
        self.cors()
        self.send_header("Access-Control-Allow-Methods","GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers","Content-Type, X-Telegram-Init-Data")
        self.send_header("Access-Control-Max-Age","600")
        self.send_header("Content-Length","0")
        self.end_headers()
    def respond(self,data,status=200,content_type="application/json; charset=utf-8"):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status);self.cors();self.send_header("Content-Type",content_type);self.send_header("Content-Length",str(len(data)))
        self.send_header("X-Content-Type-Options","nosniff");self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(data)
    def uid(self):
        if DEMO and self.client_address[0] in ("127.0.0.1","::1"): register(1);return 1
        uid=authenticate(self.headers.get("X-Telegram-Init-Data",""));register(uid);return uid
    def is_admin(self,uid): return uid==(1 if DEMO else ADMIN) and uid>0
    def admin(self,uid):
        if not self.is_admin(uid): raise PermissionError("Faqat admin uchun")
    def body(self):
        n=int(self.headers.get("Content-Length","0"))
        if n<0 or n>MAX_BODY: raise ValueError("So‘rov hajmi juda katta")
        data=json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data,dict): raise ValueError("So‘rov noto‘g‘ri")
        return data
    def do_GET(self): self.route("GET")
    def do_POST(self): self.route("POST")
    def route(self,method):
        try:
            url=urllib.parse.urlparse(self.path);path=url.path;query=urllib.parse.parse_qs(url.query)
            if path in ("/","/market/v9") and method=="GET": return self.respond(MINI_APP_HTML.encode("utf-8"),content_type="text/html; charset=utf-8")
            if path=="/version" and method=="GET": return self.respond({"version":9,"instance":INSTANCE})
            if path=="/health" and method=="GET": return self.respond({"ok":True,"demo":DEMO})
            if path=="/api/vip/config" and method=="GET":return self.respond(vip_config())
            if path=="/api/catalog/version" and method=="GET":
                return self.respond({"version":catalog_revision()})
            if path=="/api/catalog" and method=="GET":
                revision=catalog_revision()
                offset=integer(query.get("offset",["0"])[0],0,1000000,"Offset")
                batch=catalog(query.get("category",[""])[0],query.get("q",[""])[0][:80],limit=51,offset=offset)
                return self.respond({"items":batch[:50],"more":len(batch)>50,"version":revision,"demo":DEMO,"business_phone":BUSINESS_PHONE,"business_telegram":BUSINESS_TELEGRAM})
            if path=="/api/me":
                try: uid=self.uid()
                except PermissionError: return self.respond({"authenticated":False,"admin":False,"demo":DEMO})
                return self.respond({"authenticated":True,"admin":self.is_admin(uid),"demo":DEMO})
            uid=self.uid()
            if method=="GET" and path=="/api/vip/requests":return self.respond({"requests":vip_requests(uid)})
            if method=="POST" and path=="/api/vip/request":
                raise PermissionError("VIP reklama uchun anonim murojaat yuboring.")
            if method=="GET" and path=="/api/my-listings": return self.respond({"items":my_listings(uid)})
            if method=="GET" and path=="/api/orders": return self.respond({"orders":orders(uid)})
            if method=="POST" and path=="/api/order":
                i,new=create_order(uid,self.body())
                if new: notify(ADMIN,f"📦 Yangi buyurtma #{i}. Admin panelni oching.")
                return self.respond({"id":i})
            if method=="POST" and path=="/api/listing":
                i=save_item(self.body(),uid)
                if not owner_is_admin(uid):notify(ADMIN,f"📱 Yangi e’lon #{i}. Tasdiqlash kerak.")
                return self.respond({"id":i,"published":owner_is_admin(uid)})
            if method=="POST" and path=="/api/support":
                msg=safe_text(self.body().get("message",""),300,"Xabar")
                if not msg: raise ValueError("Xabar yozing")
                with db() as c: i=c.execute("INSERT INTO tickets(user_id,message,created) VALUES(?,?,?)",(uid,msg,int(time.time()))).lastrowid
                notify(ADMIN,f"💬 Yangi murojaat #{i}.")
                return self.respond({"id":i})
            if path.startswith("/api/admin/"):
                self.admin(uid)
                if method=="GET" and path=="/api/admin/data":
                    with db() as c:
                        tickets=[dict(r) for r in c.execute("SELECT id,message,status,created FROM tickets ORDER BY id DESC LIMIT 100")]
                        stats={"users":c.execute("SELECT COUNT(*) FROM users").fetchone()[0],"items":c.execute("SELECT COUNT(*) FROM items WHERE published=1").fetchone()[0],"orders":c.execute("SELECT COUNT(*) FROM orders").fetchone()[0]}
                    return self.respond({"items":catalog(admin=True),"orders":orders(),"tickets":tickets,"stats":stats,"vip_config":vip_config(),"vip_requests":vip_requests()})
                if method=="POST":
                    data=self.body()
                    if path=="/api/admin/vip/config":save_vip_config(data);return self.respond({"ok":True})
                    if path=="/api/admin/vip/decide":
                        i=integer(data.get("id"),1,10**9,"ID");uid2=decide_vip(i,data.get("action"));notify(uid2,f"VIP #{i}: "+("Faollashtirildi" if data.get("action")=="active" else "Rad etildi"));return self.respond({"ok":True})
                    if path=="/api/admin/mark-vip":
                        mark_vip(uid,integer(data.get("id"),1,10**9,"ID"),data.get("enabled") is True);return self.respond({"ok":True})
                    if path=="/api/admin/item": return self.respond({"id":save_item(data,uid,True,integer(data["id"],1,10**9,"ID") if data.get("id") else None)})
                    if path=="/api/admin/publish": set_published(integer(data.get("id"),1,10**9,"ID"),data.get("published") is True);return self.respond({"ok":True})
                    if path=="/api/admin/status":
                        i=integer(data.get("id"),1,10**9,"ID");status=data.get("status");customer=set_status(i,status);notify(customer,f"Buyurtma #{i}: {STATUSES[status]}");return self.respond({"ok":True})
                    if path=="/api/admin/ticket":
                        i=integer(data.get("id"),1,10**9,"ID");reply=safe_text(data.get("reply",""),300,"Javob")
                        if not reply: raise ValueError("Javob yozing")
                        with db() as c:
                            row=c.execute("SELECT user_id FROM tickets WHERE id=?",(i,)).fetchone()
                            if not row: raise ValueError("Murojaat topilmadi")
                            c.execute("UPDATE tickets SET status='answered' WHERE id=?",(i,))
                        notify(row["user_id"],f"JS PHONE · Murojaat #{i}\n{reply}")
                        return self.respond({"ok":True})
            return self.respond({"error":"Topilmadi"},404)
        except PermissionError as e: return self.respond({"error":str(e)},403)
        except (ValueError,KeyError,TypeError,OverflowError) as e: return self.respond({"error":str(e)[:250]},400)
        except Exception: return self.respond({"error":"Server xatosi. Qayta urinib ko‘ring."},500)


# Mini App dizayni: alohida index.html kerak emas.
MINI_APP_HTML = r'''<!doctype html><html lang="uz"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>JS Phone Market — Market & Service</title>
<style>
:root{--blue:#1467ed;--navy:#0f2c53;--muted:#647895;--line:#e1e8f2;--bg:#f3f7fc;--white:#fff;--green:#12825d}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:#142742;font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}.app{max-width:1080px;margin:auto;padding:0 16px 100px}.header{display:flex;justify-content:space-between;align-items:center;padding:18px 2px;gap:10px}.logo{display:flex;align-items:center;gap:10px}.brandicon{height:43px;width:43px;display:grid;place-items:center;background:var(--blue);color:white;border-radius:13px;font-weight:900;font-size:22px}.logo strong{font-size:18px;letter-spacing:-.5px;display:block}.logo small{font-size:10px;letter-spacing:2px;color:var(--muted);font-weight:700}.chip{background:#e4edff;color:#145ab9;border-radius:30px;padding:6px 10px;font-size:11px;font-weight:700}.hero{background:linear-gradient(120deg,#10345e,#1962c5);color:white;padding:25px;border-radius:24px;position:relative;overflow:hidden;min-height:160px;display:flex;flex-direction:column;justify-content:center}.hero:after{content:"";position:absolute;right:-30px;top:-88px;width:220px;height:240px;border-radius:40px;border:2px solid #ffffff25;transform:rotate(30deg);box-shadow:0 0 0 22px #ffffff0c,0 0 0 48px #ffffff0b}.hero h1{font-size:27px;line-height:1.2;max-width:360px;margin:8px 0}.hero p{color:#c2dcff;margin:6px 0;max-width:260px}.eyebrow{font-size:10px;letter-spacing:2px;font-weight:800;color:#add2ff}.search{width:100%;padding:13px 16px;margin:18px 0 11px;border:1px solid var(--line);border-radius:13px;background:white;font:inherit;outline-color:var(--blue)}.tabs{display:flex;gap:8px;overflow:auto;padding:2px 0 12px}.tabs button,.smallbtn{border:1px solid var(--line);background:white;border-radius:10px;padding:9px 12px;white-space:nowrap;color:var(--navy);font-weight:650;cursor:pointer}.tabs button.active{background:var(--blue);border-color:var(--blue);color:white}.main-title{display:flex;justify-content:space-between;align-items:center;margin:12px 0}.main-title h2,h2{font-size:22px;margin:0}.main-title span{font-size:13px;color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}.product,.card{background:white;border:1px solid var(--line);border-radius:17px;overflow:hidden}.product{display:flex;flex-direction:column}.product .media{height:145px;background:linear-gradient(140deg,#edf5ff,#dce9ff);display:grid;place-items:center;overflow:hidden}.media img{width:100%;height:100%;object-fit:contain}.iconart{font-size:51px;line-height:1;filter:drop-shadow(0 5px 7px #193d7b20)}.product .body{padding:13px;display:flex;flex-direction:column;flex:1;gap:5px}.tag{text-transform:uppercase;font-size:10px;color:var(--blue);font-weight:800;letter-spacing:.8px}.product strong{font-size:15px}.desc{font-size:12px;color:var(--muted);white-space:pre-wrap;overflow-wrap:anywhere}.price{font-size:18px;font-weight:800;color:#1163d6;margin-top:5px}.stock{color:var(--green);font-size:11px}.btn{font:inherit;font-weight:750;cursor:pointer;background:var(--blue);color:white;border:0;border-radius:10px;padding:11px 15px}.btn:disabled{opacity:.45;cursor:not-allowed}.btn.secondary{color:var(--blue);background:#eaf1ff}.btn.danger{color:#b92e42;background:#ffedf0}.product .btn{margin-top:auto;width:100%;font-size:12px;padding:9px}.card{padding:17px;margin:12px 0}.card h3{margin:0 0 12px;font-size:16px}.row{display:flex;align-items:center;justify-content:space-between;gap:10px}.row.wrap{flex-wrap:wrap}.field{display:flex;flex-direction:column;gap:5px;margin:10px 0}.field label{color:var(--muted);font-size:12px;font-weight:750}.field input,.field textarea,.field select{width:100%;border:1px solid var(--line);border-radius:10px;padding:11px;background:white;color:#142742;font:inherit}.field textarea{min-height:78px;resize:vertical}.field input:focus,.field textarea:focus{outline:2px solid #77b0ff}.fields{display:grid;grid-template-columns:1fr 1fr;gap:8px}.bottom{position:fixed;bottom:0;left:0;right:0;background:#fffffff5;border-top:1px solid var(--line);display:flex;justify-content:center;padding:7px 0 calc(7px + env(safe-area-inset-bottom));z-index:5}.bottom nav{width:min(100%,760px);display:flex;justify-content:space-around}.bottom button{position:relative;flex:1;background:none;border:0;color:var(--muted);font-size:10px;font-weight:650;cursor:pointer}.bottom button span{display:block;font-size:23px;margin-bottom:3px}.bottom button.active{color:var(--blue)}.cart-count{display:inline-block!important;position:absolute;top:0;left:53%;min-width:18px;padding:1px 4px;background:#ee4967;color:white;font-size:10px!important;border-radius:20px}.muted{color:var(--muted);font-size:13px}.line{padding:12px 0;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;gap:12px}.line:last-child{border:0}.line strong{font-size:14px}.qty{display:flex;align-items:center;gap:8px}.qty button{border:0;border-radius:8px;color:var(--blue);font-size:17px;background:#e8f0ff;width:30px;height:30px}.statgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.statgrid div{background:#edf4ff;border-radius:12px;padding:14px 10px;font-size:12px;color:var(--muted)}.statgrid b{font-size:23px;display:block;color:var(--navy)}.notice{background:#fff3dc;color:#76500b;padding:12px;border:1px solid #f5deae;border-radius:12px;margin:10px 0;font-size:13px}.empty{padding:38px 12px;text-align:center;color:var(--muted)}.toast{position:fixed;bottom:85px;left:50%;transform:translateX(-50%);background:#0f2d51;color:white;padding:12px 18px;border-radius:12px;max-width:90%;z-index:9;box-shadow:0 6px 20px #0002}.hidden,[hidden]{display:none!important}.details{color:var(--muted);font-size:12px}.mini{font-size:12px}.badge{font-size:11px;color:#1769bd;background:#e4efff;padding:4px 8px;border-radius:20px;display:inline-block}.preview{width:100px;height:100px;object-fit:contain;margin-top:8px;border-radius:10px;background:#f2f5fa}.phone-link{color:var(--blue);text-decoration:none}@media(min-width:700px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}.hero{min-height:205px;padding:35px}.hero h1{font-size:36px}.product .media{height:180px}}@media(max-width:350px){.app{padding-left:10px;padding-right:10px}.grid{grid-template-columns:1fr 1fr}.product .body{padding:9px}.price{font-size:15px}.bottom button{font-size:9px}}
.photo-pair{display:grid;grid-template-columns:1fr 1fr;gap:5px;width:100%;height:100%;padding:6px}.photo-tile{border:0;padding:0;background:#dfeaff;border-radius:9px;position:relative;overflow:hidden;cursor:pointer;min-width:0}.photo-tile img{width:100%;height:100%;object-fit:contain}.photo-tile span{position:absolute;bottom:4px;left:5px;color:white;background:#183a62d9;padding:3px 6px;font-size:10px;border-radius:5px}.photo-fields{border:1px solid var(--line);border-radius:13px;background:#f8fbff;padding:12px}.photo-fields h4{margin:0 0 8px}.photo-fields .field input{font-size:12px;padding:7px}.photo-fields .preview{width:100%;max-height:150px}.preview-modal{width:min(90vw,620px);border:0;border-radius:14px;padding:12px;background:white;color:#142742}.preview-modal::backdrop{background:#0c1e39b5}.preview-modal img{width:100%;max-height:70vh;object-fit:contain}
.vip-card{border:1px solid #e9b94d!important;background:#fffaf0}.vip-tag{background:#fff0bf;color:#8b5e00;font-size:11px;font-weight:800;padding:4px 7px;border-radius:7px;align-self:flex-start}.vip-panel{background:linear-gradient(135deg,#fff9e5,#fff1c9);border:1px solid #e9ca80;color:#654900}.vip-panel .btn{background:#a97405;color:white}.vip-panel h3{color:#604500}.vip-admin{border:1px solid #e9ca80}
.hero{background:linear-gradient(118deg,#103936,#17594f);padding:26px 20px}.quick{display:flex;gap:8px;flex-wrap:wrap;margin-top:18px}.quick button{padding:10px 14px;border:0;border-radius:12px;background:#effbf5;color:#10483e;font-weight:700}.quick button+button{background:#c0e9dc}.brandicon,.btn{background:#126450}.vip-card{border:2px solid #bf9138!important}.pick{display:flex;align-items:center;gap:8px;background:#f1f7f5;border-radius:10px;margin:6px 0;padding:10px}.pick input{width:auto}.card fieldset{border:0;padding:0;margin:0 0 14px}.card legend{font-weight:700}.card .field{margin-top:10px}.tabs button.active{background:#126450}.bottom nav button{min-width:0;flex:1}
</style><script src="https://telegram.org/js/telegram-web-app.js"></script></head>
<body><main class="app"><header class="header"><div class="logo"><div class="brandicon">JS</div><div><strong>JS PHONE</strong><small>MARKET & SERVICE · V9</small></div></div><span id="mode" class="chip">KATALOG</span></header><div id="connection" role="status">Katalog yuklanmoqda…</div><section id="screen"></section></main>
<div class="bottom"><nav id="nav"></nav></div><div id="toast" class="toast hidden" role="status"></div><dialog class="preview-modal" id="photoModal"><div class="row"><strong id="photoTitle">Rasm</strong><button class="smallbtn" data-action="close-photo">Yopish ✕</button></div><img id="largePhoto" alt="Mahsulot rasmi"></dialog>
<script>
'use strict';
const tg=window.Telegram?.WebApp;try{tg?.ready();tg?.expand()}catch(e){}
const $=id=>document.getElementById(id), esc=v=>String(v??'').replace(/[&<>"']/g,s=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[s]));
const categories={phone:['📱','Telefonlar'],accessory:['🎧','Aksessuarlar'],repair:['🔧','Ta’mirlash']}, statuses={new:'Yangi',accepted:'Qabul qilindi',ready:'Tayyor',done:'Yakunlandi',cancelled:'Bekor qilindi'};
let items=[],me={authenticated:false,admin:false},business='',businessTelegram='',contactItem=null,cart=new Map(),page='shop',filter='',q='',adminData=null,editId=null,photo='',photoBack='',pendingImages=0,busy=false,requestId=null;
const money=(p,c)=>Number(p).toLocaleString('uz-UZ')+' '+(c==='USD'?'$':'so‘m');
function toast(text){$('toast').textContent=text;$('toast').classList.remove('hidden');clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').classList.add('hidden'),3200)}
async function api(path,data){let headers={'X-Telegram-Init-Data':tg?.initData||''};let opt={headers};if(data!==undefined){headers['Content-Type']='application/json';opt.method='POST';opt.body=JSON.stringify(data)}let r=await fetch(path,opt);let v=await r.json();if(!r.ok)throw Error(v.error||'Server xatosi');return v}
let revision=-1,catalogFetching=false,requestSerial=0;
async function getCatalog(){
 const serial=++requestSerial;let result=await api('/api/catalog'),all=[...result.items],next=result;
 while(next.more){next=await api('/api/catalog?offset='+all.length);if(!next.items.length)break;all.push(...next.items)}
 if(serial!==requestSerial)return false;
 items=Array.from(new Map(all.map(x=>[x.id,x])).values());business=result.business_phone;businessTelegram=result.business_telegram||'';revision=result.version;return true
}
async function load(){let [_,user,cfg]=await Promise.all([getCatalog(),api('/api/me'),api('/api/vip/config')]);me=user;tariff=cfg;$('connection').hidden=true;$('mode').textContent=me.demo?'DEMO':me.admin?'ADMIN':'KATALOG';render()}
async function refreshCatalog(force=false){
 if(catalogFetching)return;catalogFetching=true;
 try{let v=await api('/api/catalog/version');if(force||v.version!==revision){if(await getCatalog()&&page==='shop'&&$('products'))renderProducts();}}
 catch(e){if(force)toast(e.message)}finally{catalogFetching=false}
}
setInterval(()=>{if(page==='shop'&&!document.hidden)refreshCatalog()},3000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&page==='shop')refreshCatalog()});window.addEventListener('focus',()=>{if(page==='shop')refreshCatalog()});
let tariff={price:5000,currency:"UZS",days:7};
function nav(){let links=[['shop','🏠','Katalog'],['sell','✉','Reklama'],['cart','🛒','Savatcha'],['orders','📦','Buyurtma'],['contact','💬','Aloqa']];if(me.admin)links.push(['admin','⚙️','Admin']);$('nav').innerHTML=links.map(([k,i,n])=>`<button data-page="${k}" class="${page===k?'active':''}"><span>${i}</span>${esc(n)}${k==='cart'?'<span class="cart-count">'+[...cart.values()].reduce((a,b)=>a+b,0)+'</span>':''}</button>`).join('');}
function card(item){let cat=categories[item.category],photos=[['image','Old tomoni'],['image_back','Orqa tomoni']].filter(([k])=>item[k]);let img=photos.length?'<div class="photo-pair" style="grid-template-columns:repeat('+photos.length+',1fr)">'+photos.map(([k,label])=>`<button class="photo-tile" data-photo="${item.id}" data-side="${k}" aria-label="${label}"><img alt="${esc(item.name)} — ${label}" src="${esc(item[k])}"><span>${item.category==='phone'?label:'Rasm'}</span></button>`).join('')+'</div>':'<div class="iconart">'+cat[0]+'</div>';return `<article class="product ${item.vip_active?'vip-card':''}"><div class="media">${img}</div><div class="body">${item.vip_active?'<span class="vip-tag">⭐ VIP · Pullik reklama</span>':''}<span class="tag">${item.source==='listing'?'📣 E’lon':cat[1]}</span><strong>${esc(item.name)}</strong><div class="desc">${esc(item.description)}</div><div class="price">${money(item.price,item.currency)}</div><div class="stock">${item.stock===-1?'Xizmat · narx tasdiqlanadi':item.stock===0?'Tugagan':item.stock+' dona mavjud'}</div><button class="btn" data-add="${item.id}" ${item.stock===0?'disabled':''}>${item.category==='repair'?'Xizmatni tanlash':'Savatchaga +'} </button><button class="smallbtn" data-contact-item="${item.id}">💬 Bog‘lanish</button></div></article>`}
function visibleItems(){return items.filter(i=>(!filter||(filter==='listings'?i.category==='phone':filter==='vip'?i.vip_active:i.category===filter))&&(!q||(i.name+' '+i.description).toLowerCase().includes(q.toLowerCase())))}
function inquiryPanel(repair){
 const choices=repair?['Ekran singan','Batareya tez tugaydi','Zaryad olmaydi','Yoqilmaydi','Boshqa muammo']:['Oddiy reklama · bepul',...(tariff.price?['VIP reklama · '+money(tariff.price,tariff.currency)+' · '+tariff.days+' kun']:[])];
 return `<h2>${repair?'Telefoningizga nima bo‘ldi?':'Anonim reklama so‘rovi'}</h2><form id="inquiryForm" class="card"><fieldset><legend>${repair?'Muammoni tanlang':'Reklama turini tanlang'}</legend>${choices.map((v,i)=>`<label class="pick"><input type="radio" name="topic" value="${esc(v)}" ${i?'':'checked'}> ${esc(v)}</label>`).join('')}</fieldset>${repair?'':'<p>Admin tasdiqlagan VIP e’lon katalog boshida chiqadi.</p>'}<label class="field">Telefon modeli<input name="model" required maxlength="65" placeholder="Masalan, iPhone 12 Pro"></label><label class="field">${repair?'Nosozlik haqida':'Holati va sotuv narxi'}<textarea name="detail" required maxlength="145"></textarea></label><p class="muted">Admin panelida murojaat raqami ko‘rinadi. Javob bot orqali keladi. Ism yoki raqamingizni yozish shart emas.</p><button class="btn">Adminga yuborish</button></form>`;
}
function shop(){let shown=visibleItems();return `<div class="hero"><div class="eyebrow">TELEFON • AKSESSUAR • SERVIS</div><h1>Sotuvdagi telefonlar</h1><div class="quick"><button data-page="sell">Reklama berish ↗</button><button data-page="repair">Ta’mirga yozilish →</button></div></div><input class="search" id="search" placeholder="Qidirish: iPhone, ekran, chexol…" value="${esc(q)}"><div class="tabs">${[['phone','📱 Telefonlar'],['vip','⭐ VIP'],['','💎 Barchasi'],['accessory','🎧 Aksessuarlar'],['repair','🔧 Ta’mirlash']].map(([k,n])=>`<button data-filter="${k}" class="${filter===k?'active':''}">${n}</button>`).join('')}</div><div class="main-title"><h2>${filter==='listings'?'Telefon e’lonlari':filter==='vip'?'VIP reklamalar':filter==='phone'?'Telefonlar':'Mahsulotlar'}</h2><div class="row"><span id="count">${shown.length} ta</span><button class="smallbtn" data-action="refresh">↻</button></div></div>${filter==='repair'?'<button class="btn" data-page="repair">Telefoningizga nima bo‘ldi? · Ustaga yozish</button>':''}<div id="products" class="grid">${shown.map(card).join('')||'<div class="empty">Hozircha tasdiqlangan e’lon yoki mahsulot yo‘q.</div>'}</div>`}
function renderProducts(){let shown=visibleItems();$('count').textContent=shown.length+' ta';$('products').innerHTML=shown.map(card).join('')||'<div class="empty">Hozircha tasdiqlangan e’lon yoki mahsulot yo‘q.</div>'}
async function myListingSection(){
 if(!me.authenticated)return;
 try{let [data,cfg,req]=await Promise.all([api('/api/my-listings'),api('/api/vip/config'),api('/api/vip/requests')]);let root=$('myListings');if(page!=='sell'||!root)return;
 let pending=new Set(req.requests.filter(r=>r.status==='pending').map(r=>r.item_id));
 root.innerHTML='<h2>Mening e’lonlarim</h2><div class="card vip-panel"><h3>⭐ VIP reklama</h3><p>'+(cfg.price?money(cfg.price,cfg.currency)+' · '+cfg.days+' kun. Tasdiqlangan e’loningiz katalog boshida VIP belgisi bilan ko‘rsatiladi.':'VIP tarifi hali belgilanmagan.')+'</p><p class="mini">Bu so‘rov, bot orqali to‘lov olinmaydi.</p></div>'+ (data.items.length?'<div class="card">'+data.items.map(i=>`<div class="line"><div><strong>${esc(i.name)}</strong><div class="details">${money(i.price,i.currency)} · ${i.published?(i.stock===0?'Sotilgan / tugagan':'Katalogda'):'Tasdiq kutmoqda / yashirin'}</div>${i.vip_active?'<span class="vip-tag">⭐ VIP faol</span>':pending.has(i.id)?'<span class="badge">VIP so‘rov kutmoqda</span>':''}</div>${cfg.price&&i.published&&i.stock>0&&!i.vip_active&&!pending.has(i.id)?`<button class="smallbtn" data-vip="${i.id}">⭐ VIP so‘rov</button>`:''}</div>`).join('')+'</div>':'<div class="card empty">Hozircha e’lon yo‘q.</div>');
 }catch(e){toast(e.message)}
}
function vipAdminPanel(data){
 let c=data.vip_config;return `<div class="card vip-admin"><h3>⭐ VIP reklama tarifi</h3><form id="vipConfig"><div class="fields">${field('vipPrice','VIP narxi',c.price,'number','required min="0" max="10000000000"')}<div class="field"><label for="vipCurrency">Valyuta</label><select id="vipCurrency"><option value="UZS" ${c.currency==='UZS'?'selected':''}>So‘m</option><option value="USD" ${c.currency==='USD'?'selected':''}>Dollar</option></select></div></div>${field('vipDays','Muddati (kun)',c.days,'number','required min="1" max="30"')}<p class="muted">0 — VIP tarifini o‘chirish. To‘lov tizimi ulanmagan.</p><button class="btn" type="submit">Tarifni saqlash</button></form></div><h2>VIP so‘rovlar</h2><div class="card">${data.vip_requests.map(r=>`<div class="line"><div><b>#${r.id} ${esc(r.name)}</b><div class="details">${money(r.price,r.currency)} · ${r.days} kun · ${{pending:'Kutmoqda',active:'Tasdiqlangan',rejected:'Rad etilgan'}[r.status]}</div></div>${r.status==='pending'?`<div class="row wrap"><button class="smallbtn" data-vipdecide="${r.id}" data-decision="active">To‘lov tasdiqlandi</button><button class="smallbtn" data-vipdecide="${r.id}" data-decision="rejected">Rad etish</button></div>`:''}</div>`).join('')||'<div class="empty">VIP so‘rov yo‘q.</div>'}</div>`
}
function field(name,label,value='',type='text',extra=''){return `<div class="field"><label for="${name}">${label}</label><input id="${name}" name="${name}" type="${type}" value="${esc(value)}" ${extra}></div>`}
function itemForm(admin,item={}){return `<form id="itemForm" class="card"><h3>${admin?(item.id?'Mahsulotni tahrirlash':'Yangi mahsulot'):'Telefon e’lonini yuborish'}</h3>${admin?'<div class="field"><label for="category">Bo‘lim</label><select id="category">'+Object.entries(categories).map(([k,v])=>`<option value="${k}" ${item.category===k?'selected':''}>${v[1]}</option>`).join('')+'</select></div>':''}${field('name','Nomi',item.name,'text','required maxlength="80"')}<div class="field"><label for="description">Tavsif (model, holati, kafolat)</label><textarea id="description" maxlength="600">${esc(item.description)}</textarea></div><div class="fields">${field('price','Narx',item.price,'number','required min="1" max="10000000000"')}<div class="field"><label for="currency">Valyuta</label><select id="currency"><option value="UZS" ${item.currency==='UZS'?'selected':''}>So‘m</option><option value="USD" ${item.currency==='USD'?'selected':''}>USD</option></select></div></div>${admin?field('stock','Ombordagi soni',Math.max(item.stock??1,0),'number','min="0" max="100000" required'):''}<div class="photo-fields"><h4>📷 Mahsulot rasmlari</h4><div class="fields"><div class="field"><label for="image" id="frontLabel">1. Old tomoni</label><input type="file" id="image" accept="image/jpeg,image/png,image/webp"><img class="preview ${item.image?'':'hidden'}" id="preview" src="${esc(item.image||'')}" alt="Old tomoni"></div><div class="field ${(item.category&&item.category!=='phone')?'hidden':''}" id="backField"><label for="imageBack">2. Orqa tomoni</label><input type="file" id="imageBack" accept="image/jpeg,image/png,image/webp"><img class="preview ${item.image_back?'':'hidden'}" id="previewBack" src="${esc(item.image_back||'')}" alt="Orqa tomoni"></div></div><p class="muted">JPG, PNG yoki WebP · har biri 900 KB gacha. Ekranda shaxsiy ma'lumot yoki bildirishnoma ko‘rinmasin.</p></div><p class="muted">Shaxsiy raqam, manzil yoki parollarni tavsifga yozmang.</p><button class="btn" type="submit">${admin?'Saqlash':'Admin tasdig‘iga yuborish'}</button>${admin&&item.id?'<button type="button" data-action="new-item" class="btn secondary">Bekor qilish</button>':''}</form>`}
function cartView(){let rows=[...cart.entries()].map(([id,n])=>({i:items.find(x=>x.id===id),n})).filter(x=>x.i);if(!rows.length)return '<h2>Savatcha</h2><div class="card empty">Savatcha bo‘sh.</div>';let totals={};rows.forEach(({i,n})=>totals[i.currency]=(totals[i.currency]||0)+n*i.price);return `<h2>🛒 Savatcha</h2><div class="card">${rows.map(({i,n})=>`<div class="line"><div><strong>${esc(i.name)}</strong><div class="details">${money(i.price,i.currency)} × ${n}</div></div><div class="qty"><button data-minus="${i.id}">−</button><b>${n}</b><button data-add="${i.id}">+</button></div></div>`).join('')}<div class="line"><strong>Jami</strong><strong>${Object.entries(totals).map(([c,p])=>money(p,c)).join(' + ')}</strong></div><form id="orderForm"><div class="field"><label for="note">Izoh (telefon modeli, nosozlik)</label><textarea id="note" maxlength="300" placeholder="Shaxsiy raqam va manzil yozmang"></textarea></div><div class="notice">Bu buyurtma so‘rovi. To‘lov olinmaydi. Xizmat narxi admin tomonidan tasdiqlanadi.</div><button class="btn" type="submit">Buyurtma so‘rovini yuborish</button></form></div>`}
function orderCard(o,admin=false){return `<article class="card"><div class="row"><strong>#${o.id}</strong><span class="badge">${statuses[o.status]||esc(o.status)}</span></div>${o.lines.map(l=>`<div class="line"><span>${esc(l.name)} × ${l.quantity}</span><strong>${money(l.price*l.quantity,l.currency)}</strong></div>`).join('')}${o.note?'<p class="desc">'+esc(o.note)+'</p>':''}${admin&&!['done','cancelled'].includes(o.status)?`<div class="field"><label>Buyurtma holati</label><select data-status="${o.id}">${Object.entries(statuses).map(([k,v])=>`<option value="${k}" ${o.status===k?'selected':''}>${v}</option>`).join('')}</select></div>`:''}</article>`}
async function adminPage(){let data=await api('/api/admin/data');if(page!=='admin')return;adminData=data;let item=data.items.find(i=>i.id===editId)||{};photo=item.image||'';photoBack=item.image_back||'';$('screen').innerHTML=`<div class="main-title"><h2>👑 Admin panel</h2><button class="smallbtn" data-action="new-item">+ Qo‘shish</button></div><div class="statgrid"><div><b>${data.stats.users}</b>Foydalanuvchi</div><div><b>${data.stats.items}</b>Mahsulot</div><div><b>${data.stats.orders}</b>Buyurtma</div></div>${vipAdminPanel(data)}${itemForm(true,item)}<h2>Katalog va e’lonlar</h2><div class="card">${data.items.map(i=>`<div class="line"><div><strong>#${i.id} ${esc(i.name)}</strong><div class="details">${money(i.price,i.currency)} · ${i.published?'Faol':'Tasdiq kutmoqda / yashirin'}</div></div><div class="row wrap"><button class="smallbtn" data-markvip="${i.id}" data-enabled="${!i.vip_active}">${i.vip_active?'VIPni tugatish':'⭐ VIP yoqish'}</button><button class="smallbtn" data-edit="${i.id}">Tahrir</button><button class="smallbtn" data-publish="${i.id}" data-value="${!i.published}">${i.published?'Yashirish':'Tasdiqlash'}</button></div></div>`).join('')||'<div class="empty">Katalog bo‘sh</div>'}</div><h2>Buyurtmalar</h2>${data.orders.map(o=>orderCard(o,true)).join('')||'<div class="card empty">Buyurtmalar yo‘q.</div>'}<h2>Murojaatlar</h2>${data.tickets.map(t=>`<div class="card"><div class="row"><b>#${t.id}</b><span class="badge">${t.status==='answered'?'Javob berildi':'Yangi'}</span></div><p class="desc">${esc(t.message)}</p><form data-ticket="${t.id}"><div class="field"><label>Javob</label><input name="reply" maxlength="300" required></div><button class="btn secondary">Javob yuborish</button></form></div>`).join('')||'<div class="card empty">Murojaat yo‘q.</div>'}`}
function requireLogin(){if(!me.authenticated){toast('Telegram bot ichidan Mini Appni oching.');return false}return true}
async function render(){nav();let s=$('screen');if(page==='shop')s.innerHTML=shop();else if(page==='cart')s.innerHTML=cartView();else if(page==='sell'||page==='repair'){s.innerHTML=inquiryPanel(page==='repair')}else if(page==='contact'){s.innerHTML=`<h2>💬 Bog‘lanish</h2><div class="card"><h3>Operatorga murojaat</h3>${business?'<p>Ish raqami: '+esc(business)+'</p>':''}${businessTelegram?'<p>Biznes Telegram: @'+esc(businessTelegram)+'</p>':''}${contactItem?'<p class="notice">E’lon: '+esc(contactItem.name)+' #'+contactItem.id+'</p>':''}<form id="supportForm"><div class="field"><label for="support">Xabar</label><textarea id="support" required maxlength="250" placeholder="Savolingizni yozing"></textarea></div><p class="muted">Shaxsiy aloqa ma’lumotlarini yubormang.</p><button class="btn">Murojaat yuborish</button></form></div>`}else if(page==='orders'){s.innerHTML='<h2>📦 Buyurtmalarim</h2><div class="card muted">Yuklanmoqda…</div>';if(!me.authenticated){s.innerHTML='<h2>Buyurtmalarim</h2><div class="card empty">Telegram orqali oching.</div>';return}try{let data=await api('/api/orders');if(page==='orders')s.innerHTML='<h2>📦 Buyurtmalarim</h2>'+(data.orders.map(o=>orderCard(o)).join('')||'<div class="card empty">Buyurtmalar yo‘q.</div>')}catch(e){toast(e.message)}}else if(page==='admin'){s.innerHTML='<h2>👑 Admin panel</h2><div class="card muted">Yuklanmoqda…</div>';try{await adminPage()}catch(e){toast(e.message)}}}
function add(id){let i=items.find(x=>x.id===id);if(!i)return;let n=cart.get(id)||0;if(i.stock===0||n>=20||(i.stock>=0&&n>=i.stock)){toast('Omborda yetarli emas');return}cart.set(id,n+1);requestId=null;toast('Savatchaga qo‘shildi');if(page==='cart')render();else nav()}
document.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;let d=b.dataset;try{
 if(d.page){contactItem=null;page=d.page;editId=null;render();if(page==='shop')refreshCatalog()}
 else if(d.contactItem){contactItem=items.find(x=>x.id===Number(d.contactItem));page='contact';render()}
 else if(d.photo){let i=items.find(x=>x.id===Number(d.photo));if(i&&i[d.side]){$('largePhoto').src=i[d.side];$('photoTitle').textContent=d.side==='image_back'?'Orqa tomoni':'Old tomoni';$('photoModal').showModal()}}
 else if(d.vip){if(!requireLogin())return;let r=await api('/api/vip/request',{id:Number(d.vip)});toast('VIP so‘rov #'+r.id+' qabul qilindi');await myListingSection()}
 else if(d.vipdecide){if(d.decision==='active'&&!confirm('To‘lov qonuniy tarzda tasdiqlangan bo‘lsa VIPni faollashtiring. Davom etasizmi?'))return;await api('/api/admin/vip/decide',{id:Number(d.vipdecide),action:d.decision});toast('VIP holati saqlandi');await load()}
 else if(d.action==='reconnect'){await connectMarket()}
 else if(d.action==='close-photo'){$('photoModal').close()}
 else if(d.filter!==undefined){filter=d.filter;render();refreshCatalog()}
 else if(d.action==='refresh'){await refreshCatalog(true);toast('Katalog yangilandi')}
 else if(d.add)add(Number(d.add));
 else if(d.minus){let id=Number(d.minus),n=(cart.get(id)||0)-1;n>0?cart.set(id,n):cart.delete(id);requestId=null;render()}
 else if(d.markvip){let enabled=d.enabled==='true';if(enabled&&!confirm('To‘lovni tekshirdingizmi? Tasdiqlasangiz VIP muddati hozir boshlanadi.'))return;await api('/api/admin/mark-vip',{id:Number(d.markvip),enabled});await load()}
 else if(d.edit){editId=Number(d.edit);await adminPage();$('itemForm').scrollIntoView({behavior:'smooth'})}
 else if(d.action==='new-item'){editId=null;await adminPage()}
 else if(d.publish){await api('/api/admin/publish',{id:Number(d.publish),published:d.value==='true'});toast('Yangilandi');await load()}
 }catch(err){toast(err.message)}});
document.addEventListener('input',e=>{if(e.target.id==='search'){q=e.target.value;renderProducts()}});
document.addEventListener('change',async e=>{try{let t=e.target;if(t.id==='category'){$('backField').classList.toggle('hidden',t.value!=='phone');$('frontLabel').textContent=t.value==='phone'?'1. Old tomoni':'Mahsulot rasmi'}
 else if(['image','imageBack'].includes(t.id)&&t.files[0]){
 let f=t.files[0];if(!['image/jpeg','image/png','image/webp'].includes(f.type)||f.size>900000){toast('JPG/PNG/WebP, 900 KB gacha');t.value='';return}
 let reader=new FileReader();const back=t.id==='imageBack',requestScreen=page,requestEdit=editId;pendingImages++;reader.onload=()=>{pendingImages--;if(!t.isConnected||page!==requestScreen||editId!==requestEdit)return;let id=back?'previewBack':'preview';if(back)photoBack=reader.result;else photo=reader.result;$(id).src=reader.result;$(id).classList.remove('hidden')};reader.onerror=()=>{pendingImages--;toast('Rasmni o‘qib bo‘lmadi')};reader.readAsDataURL(f);
 }else if(t.dataset.status){await api('/api/admin/status',{id:Number(t.dataset.status),status:t.value});toast('Holat saqlandi');await load()}}catch(err){toast(err.message)}});
document.addEventListener('submit',async e=>{e.preventDefault();if(busy||!requireLogin())return;if(pendingImages){toast('Rasmlar yuklanmoqda, biroz kuting');return}busy=true;let form=e.target,btn=form.querySelector('button[type="submit"],button:not([type])');if(btn)btn.disabled=true;
try{
 if(form.id==='inquiryForm'){
    const fields=new FormData(form);
    const message=[page==='repair'?'Ta’mir':'Reklama',fields.get('topic'),fields.get('model').trim(),fields.get('detail').trim()].join(' · ');
    const ticket=await api('/api/support',{message});
    form.innerHTML='<h3>Murojaat #'+Number(ticket.id)+' qabul qilindi</h3><p>Admin javobi Telegram botga keladi.</p><button type="button" class="btn" data-page="shop">Katalogga qaytish</button>';
 }
 else if(form.id==='vipConfig'){await api('/api/admin/vip/config',{price:$('vipPrice').value,currency:$('vipCurrency').value,days:$('vipDays').value});toast('VIP tarifi saqlandi');await adminPage()}
 else if(form.id==='itemForm'){
 let data={category:$('category')?.value||'phone',name:$('name').value,description:$('description').value,price:$('price').value,currency:$('currency').value,stock:$('stock')?.value||'1',image:photo,image_back:photoBack};if(page==='admin'&&editId)data.id=editId;
 const saved=await api(page==='admin'?'/api/admin/item':'/api/listing',data);toast(page==='admin'?'Saqlandi':saved.published?'E’lon darhol joylandi':'E’lon tasdig‘iga yuborildi');editId=null;photo='';photoBack='';await load();
 }else if(form.id==='orderForm'){
 requestId??=crypto.randomUUID?crypto.randomUUID():Date.now()+'-'+Math.random();
 let data=await api('/api/order',{items:[...cart.entries()].map(([id,quantity])=>({id,quantity})),note:$('note').value,request_id:requestId});cart.clear();requestId=null;page='orders';toast('Buyurtma #'+data.id+' qabul qilindi');await load();
 }else if(form.id==='supportForm'){let data=await api('/api/support',{message:(contactItem?'E’lon #'+contactItem.id+' · ':'')+$('support').value});toast('Murojaat #'+data.id+' qabul qilindi');form.reset()}
 else if(form.dataset.ticket){await api('/api/admin/ticket',{id:Number(form.dataset.ticket),reply:new FormData(form).get('reply')});toast('Javob saqlandi');await adminPage()}
}catch(err){toast(err.message)}finally{busy=false;if(btn)btn.disabled=false}});
async function connectMarket(){
 try{await load()}catch(e){$('connection').hidden=false;$('connection').innerHTML='Katalog bilan aloqa uzildi. <button class="smallbtn" data-action="reconnect">Qayta ulanish</button>'}
}
render();
connectMarket();
</script></body></html>
'''

# Banner tasvirining fayl ichidagi ma'lumoti.
BANNER_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAABQAAAAKACAIAAABMkUL2AAEAAElEQVR42uydd3gcxfnHZ1aSJfeiO7l3WdWWLfdesA3YNNNDSwjh"
    "RwuEEAiQ0EMIhARChxBCSwi9V2Pce6+S3HuVTu5Fsmzp98fZ8ulu725n931n3t2b98nzBJ/2ZvdmZmfns/N+v8NTW/ZjAsEt/507"
    "LZbbuoBoB3Nnv6vOsVz0Aril03KnrcBJVhfjlg/nIodwy1/mIh/bbQWwGgOtLgt90HqxnJOsLoHDOUJ1CXU9brksLnLt6qrr1FHK"
    "qivWwdzpDSZYY/arq2W/CxhjexZ+LVxsvCdIy77nMcb2LPrWdnXF+EPLPuMYY3sWf29y/3Cn1ZXR+xzGWOmSiYIdzFJ1ZfQayxgr"
    "XfYT0hQlo+dZjLHS5VNs3+6xT5ZRMJIxVrZiGtQUxXYHc1xddovlQPdjzOriNsrkQNUFO0UBrC6xEZRbrnuIhwjNKQpcddmbonAJ"
    "yEB2ihKzugwc+mWQxTLHxdKkX5C7FKwWOU6DcMjSAOkXthXUjJUY9CvU8fHv3ASlX6FrV9oKHK7YRKBfU4yEoV+GUV32WoFDwgkc"
    "/cLeCxyuWMGiXEm/sM9cNfTraIoCNAATaAVv0q/YhSt75nqcfoUOB2gFA+yi0Bcz8cZKRFa31isoVRfVsRJqpkx4rIRuBTic43qs"
    "lEq/SNWFsZhJkk84XLGw9IuwmIk8zmDQL+4zF7ok4cVMa8u/OM9cjlRdynHO7lBq90g77zxo5T/i4BxXcefKoF935T+iTMEJzOhk"
    "5z8a8jqovLHSBYkfkG8KYVuB7FjJbcz7pLz6AmwFpWMlc91YCXskIM5xJ3WE2Qpk6RcQ5zjICM5xWoBj3FJKclPr5j8L0W/8g07l"
    "Py/9EWxAAMQ50CVDOYuZEp9iyHI2Dnq1HOAmgX+9AtsKSvMfrRVGKf8RdsSXov6zc3p5ueLqWsHCFMWAuTKyr77wx0o7FU8r8QPt"
    "1RfDuPkx6JcGzqEsZrpL+ouBc2BjJV4rcFs4h5YrLv2JxXGKdU6/yNJf7Ds3ugAYBec4l9hnHNBvRq8xzKoAGHlAEMe5qPnPHPTO"
    "lbFarpoSyeaKk5WzuYl+PSdnA2xRbeYiAsDKx0pvGV/B9nvXS3/lukrAjuxcfnXJxjlI+oVtBcXSXyk4xxE6LTWcoyj9habf6BFF"
    "AIy0mIkr/SVKv7DFxjuVhfxn+/TL5bSCi42vAGZ0XFJX9LDxFQb9ShkQtPGVwlZQkf9oOC1Jhk2CapyDpV8t/bXZpMqlv5ivvpSO"
    "lTj0i4Rz0GMlbCtQlP5C4xxHOTdAfyJrfIUo/aXSCpwjNqw3cQ5y+FQu/XWV8RUJ6S/GjA6N1T1rfIWU/4gxoxMq1F3GV8ryHw24"
    "tvPuqy+U3k7MJJDsqy87YOE2k0CyPsaJMFYi+hgDj1n2WyGxpb+KKZGs8ZUDnDstAP5BhL+sXm1GoQ0BsNUpikj+Myb92pqi+E3z"
    "nznV5XqixldI0l9iz9wENb5iJFqBrPQXsLo8kf9o6LESHOckSX8BW4G68ZWjSSIQ/bprrISY1nG4+1mBTQIF4ysk6S8G/aqgRLLG"
    "Vyqlv2CtEEcATFb6C4hzgLni1o60uv0vYPIz1mo5JeMr2BGJc4e/wfFAqFzOpqwVXCv9VYdzgPSr8x9FAFiPlUjGV0hjpYeNr4iZ"
    "BCoYKz1sfKXOyQlJrY+JcyqV0oyO9BdzMkLW+Iqc9BfhXgDEOdhcY6U+xiqkvxjVhYRzQqUSsxHBwDk1Zi5CdU/smesh6S8O/WK2"
    "gtL8R0P9WAlb4y4wvvKuSaBi6S8F4yt1JoFkpb9eGSvRpL8Y9IvQCoi54hSMrxCkv/GirgOWLJwDpV8OuYsPI2dzCI5zDl7ImOQ/"
    "k/UxBmwFKdtEOcudIiZnA2wFz0p/MWZ00M9cQsZXaO4kKCtAAqc31I+VZF99AX5BG18BXa104yuksZKC8RXHoV/PjpU49Iu5STJZ"
    "6S9gK8jOFadgfIVUt8KtAG18xRljGYVnM+cC4ChTlHgCYEdK6WD+s7xnrnrjKyScszuU2j1SsfQX1vgqQaW/NPIflcrZCEh/KZi5"
    "iA0IBkoHlTdWUvB8l2gSCNsK1KW/FIyv0Gb8VKW/RMdK2CNxpb+QYxYJnHOh8RVXy+qA0l9Y+oVwcmrZ51zGWOmSH9SNn0i54gDV"
    "FUsADCn9pWdzCIZz9nPFYSYI6vMfXbnxp7XCiMnZAEd8ssZX8uRs6lrBbv6jIQvn8F994Y+Vdio+ITzfkaS/GPRLA+e09BcF55DG"
    "SshWsGt8pU4pDduc5KS/FIyv4LviaQes76DpF6fPYEl/KVGiM/qtk/+MuE0UxoyOACWSzRUnK2dzE/16Ts4G2KKuN3PBzX80iI2V"
    "rnz1xeX0e9dLf+UaX8GO7J7wfJdHv7CtoHislIJzHKHTUsM5itJfaPpFfBQoX/vF6YqI0l8yOOcO4yt3SX8BZnRId5QCnFOW/4hB"
    "v1Io0UPGV1yCUhq2FcjkPxrExkrVOAdLv1r6a7NJlUt/ven5LtjxleMc9FgJ2woUpb/QOMdRzg3Qn8gaX1nGudMOWN8g1CWxuabl"
    "6oonAHY0RYkuAAbYJNlsAySc9lMv/XUbzgG+8yBkfIXG6p41vkLKf8SY0QkV6i7jK1r5j4atbyXcWAmLc9LHSpd4vtsBC7eZBJL1"
    "MU6EsRLRxxh4zLLfCokt/SWFc6BXh+RjLFysNQGwimcurdVyyCnKmfxnTsPAAhXnXCD9JfbMTVDjK0aiFchKfwGry7v5j4YeK53g"
    "nCTpL2ArUDe+cjSnBqJfd42VENM6Dnc/K7BJoGB8hST9xaBfFZRI1vhKpfRXVivA4RwHXi0nuUkybCtAGl+BnpiWmYtU6a964yt5"
    "cjZlreBa6a86nAOkX53/aC0MPVbaxjloZYk2vmLkTAIVjJUeNr5S5+SEpNbHxDmVSmlGR/qLORkha3zlDOda9h3Pah2wEs74ynGx"
    "4lOUiA2Q3CX9xaguJJwTKpXkntKM8Maf3pT+uiT/EXCKQlH6S8j4KgyAlXu+I42VFIyvvGsSqFj6S8H4Sp1JIFnpr6fHSts4Z4tB"
    "lLYCYq44BeMrBOkvYCsA4hyo8RUHzLcye18QFAAjjfZmAmBgnDstAOa2izL9xqn855XTcejXXcZXAMkFznKniMnZAFvBs9JfjBkd"
    "9DOXkPEVmjsJygqQ09MbIt/y7qsvwC9o4yugq5VufIU0VlJI/OA49JtYY6Vj+sXcJJms9BewFWTniqvwMeZyxhkM+mUg1RXdAQt/"
    "igIr/VXWZBjVhYRzdodSu0cqlv7CGl8lqPSXRv6jUjkbAekvBTMXgAHBkNfvveD5LtEkELYVqEt/KRhfoc01qUp/iY6VsEfiSn8h"
    "xywSOOdC4yuulhJtSX9b9jufRVpAUzW+qqXfjN4xHLBUUCK5baLsT1GQ1PaIrQAoZ3OB8RWxVlCa/2itMGJyNsARn6zxlTw5m7pW"
    "AM0VNxBwDv/VF/5YaafiE8LzHUn6i0G/NHBOS39RcA5prIRsBbvGV+qU0rhTceXSXwrGVyQ3vAWYHiuX/iprhZANkBCkv1jGV46L"
    "5TK7oiKck5H/iDGjU9YKrjW+UidnA2xR15u5KNj6xFA3Vrry1ReX0+9dL/2Va3wFO7J71/MdhX5hW0HxWCkF5zhCp6WGcxSlv9D0"
    "C3tuIJw75YC1+Dtl4ydYBwNrhboCYGScA1379fcYyawKgD0s/QWY0XG8O1cyzinLf8SgXymU6CHjKy5BKQ3bCmTzH3kMAJYxVqrG"
    "OVj61dJfm02qXPqbQJ7vEPSLhHPQYyVsK1CU/kLjHEc5N0B/Imt8hSj9pdIK0qS/QQesEAGwRJyTbZRtfTxQvkmy23AOotUdzOgY"
    "TnWhsbp69Z+78h8xZnRChbrL+Ipu/mPtXww9VqLinPSx0iWe73bAwm0mgYQTP7w/ViL6GAOPWfZbIbGlv4op0X3GV6p3/WXKcc4x"
    "NAH8RBWbJMO2AlHjKyTpL7FnLlUzF8jmlyf9pWB8xcFP76i6EiD/MfQvRkKOlZyu9BewFagbXzmaJALRr7vGSohpHYe7nxXYJFAw"
    "vkKS/mLQrwpKJGt8pVL6WyfMHbCo4FxU+jVzwFKBczSkv6fq5JQAeKq9KUrs5vL3GMEs5T+7y8dYqvRXvfGVPDmbslZwrfRXHc4B"
    "0q/Of3QQRkKOlRj0izRWetj4iphJoIKx0sPGV+qcnNDGSjycU6mUZnSkv5iTEbLGV4A4JzuVV7nxlTVGPSUAnowzRRHABJzf6Vrj"
    "K6VyNknPXLIbf3pT+uuS/EdQH2Nyoz1x4yseA4DRPd+RxkoKxlfeNQlULP2lYHylziSQrPQ38cZKR1kosNJfYPplqqrLBs6pl/4C"
    "tgKg9BeGfq0nP1MwvpJlbBS3CNgXMmR9jAGfuVJyxZ3lThGTswG2AhzOcVrSX4wZHfSYQsj4Cs2dBGUFCGOKEgrALpb+Ij70tPEV"
    "OnwqML5CGispJH5wHPrVYyUF4yva0l/AVpCdK07B+Aqg2JZ9YlhAA9Ivg62uCAcsWJwTqkLVz1xOUinNCMvZBP7grlxxHJxDmdFB"
    "/Biy+Y9K5WwEpL8UzFyw5GwGSr/3gue7RJNA2NGHuvSXgvEV2oyfrOc7zbES9kjcsRJyzCKBcy40vuJqWZ0ziqn1DFf6S4USyRpf"
    "iZ/PikbFggBYYisAytlcYHwl8c6VjHPcXdJfAjMfssZX8uRs6loBP1fccIZz+K++8MdKOxWfEJ7vSNJfDPqlgXNa+ouCc0hjJWQr"
    "2DW+UqeUhm1OctJfCsZXslgdDudiTI+DDlhixXKkfkrFmDej5yjGWOmKqUD0C3rnkpX+Qs7oqOaKk5WzuYl+PSdnA2xR15u5UNn6"
    "xJAyVrry1ReX0+9dL/2Va3wFO7IngOc7JP3CtoLisVIKznGETksN5yhKf6Hpl8iMH1n6GzdKl0wUKVLGPrqxLyKj12gW5oClFOdU"
    "GF9RSS6AfieCtI7v3Y0/vWl8JfQ9NxlfcQlKadhWIJv/yKM2hiHFJkE1zsHSr5b+2mxS5dLfhPN8Bza+Ii39pWB8haaUZhjJz/jT"
    "ETX0S1r6e2oPpEXfyJsUWhxupEt/XY9zkMOncumvq4yvSEh/MWZ0aKzuWeMrpPxHjBmdUKHuMr6im/8YuwwD8mRkX32h9HZiJoFk"
    "X33ZAQu3mQS6LfHDU2Mloo8x8JhlvxUSW/qrmBLJGl/Jlv6itEJG4VjGWOnSSaA4x1CrC3iKElH7MQXAEmc+RI2vkKS/xJ65CWp8"
    "xUi0AlnpL2B1JUD+Ywxk4HUB2LsmgWSlv4DjAXXjK0eTRCD6dddYCTGt43D3swKbBBImgfZnK7J9jFVQIlnjK5XSX1mtEPHt0xbQ"
    "3yumX05yk2TYVuAsoyC2AFi59JeS8RVsK3Du8Dc4vgWVy9mUtYJrpb/qcA6QfnX+IzRbG14fKzHoF2ms9LDxFTGTQAVjpYeNr9Q5"
    "OUkZK2FxTqVSmtGR/mJORsgaXwHinGx1LZLxlaxNkpliH2MV0l+M6kLCOaTXK3KfuWQ3/vSm9Ncl+Y/4PsbqW4Fs/iOPX7qBVjVI"
    "YyUF4yvvmgQqlv5SML5SZxJIVvqbwGOlrXcPSsdPyJO7y/gKQfoL2AqAOAeaK27hIckzep/DrDhgwUp/HY/2ZxywAHEO9oUMWR9j"
    "wGcuZq64o3uCrJwNsBU8K/3FmNFBP3MJGV+huZOgrABhTFHMPza8/OoL8kGFTb+eGiuhZsqEx0oKiR8ch371WEnB+Iq29BewFWTn"
    "iiswvkIyTpJCvwynuoR+t7uMr5zinIUdgKGqCwnn7A6ldo9ULP2FNb5KUOkvjfxHpXI2AtJfCmYuUuVsBk4Pd5fnu0STQNjRh7r0"
    "l4LxFdqMn6znO82xEvZI3LEScswigXMuNL7ialkdEOdkpPIyNOMrFZTIkRtXIs4BOTRIbAWlueIwEwTJ0l/AVlCa/2itMGJyNsAB"
    "gazxlTw5m7pWkJIrzh0AMP6rL/yx0k7FJ4TnO5L0F4N+aeCclv6i4BzSWAnZCnaNr9QppWGbk5z0l4LxldWDW/YN7oH0LXQbiqc7"
    "wa+W2/kZJhbQ5IyvTDpYFAcs5cZXeK9XVLcC2VxxsnI2N9Gv5+RsgC3qejMXKlufmH7BsH8yWOMrF0h/Gc7NT2CsVPrqi4b0F2dy"
    "LhfnIOkXthUUj5VScI4jdFpqOEdR+gtNv7DnlmF8pZoSEaW/jEqx7jC+opQrLsX4ikvqM27b+NObxldC33OT8RWXoJSGbQWy+Y9c"
    "rDEMxA5KbKy000+19NdmkyqX/iac5zuw8RVp6S8F4ys0pTTDSH4mAxLA9Kulv6eiZZ9xLP4eSMqlv/Jw7pQD1vLJssYZ6+MBSaU0"
    "7LDsNekvxowOjdU9a3yFlP+IMaMTKtRdxld08x9tVL4B15VJj5WwOCd9rHSJ57sdsHCbSaDbEj88NVYi+hgDj1n2WyGxpb+KWZ2T"
    "rC7mGekvBs4x1OoCnqLEq/26DlgSW4Go8RWS9JfYMzdBja8YiVYgK/0FrK4EyH8Ukv5aB2AXjZWcrvQXcDygbnzlaJIIRL/uGish"
    "pnWORiXlNgl0TQItzVZk+xiroESyxlcqpb+yWkEp/cbaA4mT3CQZthUgja9AT0zLx1iq9Fe98ZU8OZuyVnCt9FcdzgHSr85/lMLW"
    "hofGSgz6RRorPWx8RcwkUMFY6WHjK3VOTlLGSlicU6mUZnSkv5iTEbLGV+Skvwj3AiDOyTDKBvMxruuARUH6i1FdSDgnVCoxGxEM"
    "nFNj5iJU98SeuR6S/uLQL2YrkM1/5DZLNzAeSgpwDsv4yrsmgYqlvxSMr9SZBJKV/ibwWGnr3QPKpB4I55iq6rKBc+qlv4CtAIhz"
    "oMZXHDKVF+DhaGIB7fyZC4hzsC9ktPRXrIOBvvghK2cDbAXPSn8xZnTQz1xCxldo7iQoK0AYUxSB6zAgiiTw6gvyQYVNv54aK6Fm"
    "yoTHSgqJHxyHfvVYScH4irb0F7AVZOeKUzC+OvPvln3PY7H2QELOBFNmfCUR52Clv5AdjKRSmhGWswG+86CVK46Dc26S/tLIf1Qq"
    "ZyMg/aVg5qJGzhZ6pOG4h7vL812iSSDs6ENd+kvB+Aptxk/W853mWAl7JO5YCTlmkcA5FxpfcbWsDohz2vhK5rAc/dsZPUMtoJVL"
    "f61ewGkHrBmSWgE5Vxx8iqJe+gvYCkrzH60VRkzOBjjikzW+kidnU9cKUnLFLbacIXGsxKlxssZXiSX9xaBfGjinpb8oOIc0VkK2"
    "gl3jK3VKadjmJCf9pWB8pQDn4v4h9h5IHH61nBJIYBTLUZtL/p2NL/2FnNGR3CSZEZazuYl+PSdnA2xR15u5UNn6xPoXDFn06y7p"
    "L8O5+QmMlUpffdGQ/uJMzuXiHCT9wraC4rFSCs5xhE5LDecoSn+h6Rf23OSMrxC6ImcUU+sZYekvo4pzgFcrxfiK4925knFOWf4j"
    "Bv1KoUQPGV9xCUpp2FYgm//InTQGNwVg5cZXMGOlnX6qpb82m1S59DfhPN+Bja9IS38pGF+hKaUZRvIz/nREDf26S/pLpRUcik/r"
    "7IEES7/ulP6etoCeZm08oGp8RRbnAN95EDK+QmN1zxpfIeU/YszohAp1l/EV3fxHBrTxp+G9sRIW56SPlS7xfLcDFm4zCXRb4oen"
    "xkpEH2PgMct+KyS29FcxJXKS1cU8I/3FwDmki1L+gl5uKxA1vkKS/hJ75iao8RUj0Qpkpb+A1ZUA+Y/Opb+mAOyisZLTlf4CjgfU"
    "ja8cTRKB6NddYyXA7+JAr76Ax0rYI5WaBNqV/mLQrwpKJGt8pVL6K6sVyNIvB94kOaPXWMZY6bKfFL8HcTZFAUrY5Ywxf4/hLJoD"
    "Fi0fY6nSX/XGV/LkbMpawbXSX3U4B0i/Ov9ROltHArC7xkoM+kUaKz1sfEXMJFDBWOlh4yt1Tk5SxkpYnFOplGZ0pL+YkxGyxlfk"
    "pL8I9wKg8RVsrrhSH2MV0l+M6kLCOaFSqZqlkd3405vSX5fkP0rxMVbcCmTzHyGkv7X/MiTVuAuMr7xrEqhY+kvB+EqdSSBZ6W8C"
    "j5W23j2gTOqBcI6pqi4bOKde+gvYCoA4B2p8xWFzU11lfJXR8yzGWOnyKaD0KzQeaOMrBpJc4Cx3ipicDbAVPCv9xZjRQT9zCRlf"
    "obmToKwAYUxRHEyVOGOMGe579QX5oMKmX0+NlVAzZcJjJYXED45Dv3qspGB8RVv6C9gKsnPFKRhfxTq4Zd/zGGN7Fn0roRU4cqaw"
    "xKe3MP2qf+ZykkppRljOBtHqzugXf+PPBJX+0sh/VCpnIyD9pWDmokbOFvdIgwD9KsI573u+MzmJHx6S/hL2fKc5VsIeiTtWQo5Z"
    "JHDOhcZXXC2rA0p/yRlfCfGXu7aJQqwuoSlKRsFIxljpimlADg0SWV1prjjMBEGy9BewFZTmP1orjJicDXBEImt8JU/Opq4VpOSK"
    "25mL8xgATNTzndE1vkos6S8G/dLAOS39RcE5pLESshXsGl+pU0rDNic56S8F4ytZrO4M51r2GccY27P4B/irxZL+UqJEpcZXknCO"
    "ww8Q5HBOxjZRGDM6Za3gWuMrdXI2wBZ1vZkLla1PHC4zGQj06y7pL8O5+QmMlUpffdGQ/uJMzuXiHEdI/PDEWCkF5zhCp6WGcxSl"
    "v9D0C3tuqsZXkNJfzjIKz5H9IkYyzpFRSgctoFFwDjZXXIrxlax9sdy28ac3ja+Evucm4ysuQSkN2wpk8x9Bja9Cw0CscaUmgVr6"
    "i9CkyqW/Cef5Dmx8RVr6S8H4Ck0pzTCSn/GnI2ro113SXyrBgcf8U8WVLv3RaSuQxTlitX9qD6REML4iIf3FmNGhsbpnja+Q8h8x"
    "ZnRChbrL+Ipu/iPD3PjTwMI5KWMlLM5JHytd4vluByzcZhLotsQPT42ViD7GwGOW/VZIbOmvYlbnFKrLMQXE7g3Aq+W4Tk4ZvcYw"
    "4U2A5S9mqtgkGbYViBpfIUl/iT1zE9T4ipFoBbLSX8DqSoD8R2DpL4sBwGRNAslKfwHHA+rGV44miUD0666xEmJah/nqi8oTS6lJ"
    "oF3pLwb9qqBEssZXKqW/slrBIz7G7pL+2p+iSJf+UjK+gm0Fzh3+Bse3oHI5m7JWcK30Vx3OAdKvzn+Uztaxr90gP1Zi0C/SWOlh"
    "4ytiJoEKxkoPG1+pc3KSMlbC4pxKpTSjI/3FnIyQNb6iKv0FpV+GU12Oi7U2RYm5CTCC8RXsM5es8ZVSOZukZy7ZjT+9Kf11Sf6j"
    "FB9jxa1ANv8RTfobAcDyxkoKxlfeNQlULP2lYHylziSQrPQ3gcdKW+8eUCb1QDjHVFWXDZxTL/0FbAVAnIOhXwSQ4IyczSE4zsG+"
    "kCGLc4DFSskVd7akQ0zOBtgKnpX+YszooJ+5hIyv0NxJUFaAMKYoDqZK0b9jAN/8ajzfhXqFNr5iaNJfhnPz49Cv6rEyak/SY6VU"
    "+sXcJJms9BewFWTnilMwvqLSCkjGV9DdxF3GV+YH+wtGMsbKVkyzRb+4Mx/oKYrdodTukYqlv7DGVwkq/aWR/6hUzkZA+kvBzEWN"
    "nM1eJRie8HyXaBIIO/pQl/5SML5Cm2uS9XynOVbCHok7VkKOWSRwzoXGV1wtJQLiHCz9esT4CilXHKO6HOEckEODxFYAlLO5wPiK"
    "0WoFpfmP1gojJmcDHPHJGl/Jk7OpawUpueJ25uIx58CGsqk5NM5JMr5KLOkvBv3SwDkt/UXBOaSxErIV7BpfqVNKwzYnOekvBeMr"
    "XFZv2Xc8Y2zPou8AcY7Dr5Yrp1/kAYGq8VVwE+CyVTMABgQuc5xRhHOw20SRlbO5iX49J2cDbFHXm7lQ2foEepmJMzMNsCtffXE5"
    "/d710l+5xlewI3sCeL5zWYkfbhsrpeAcR+i01HCOovQXmn5hz03O+Mpd0l8yOOcO4yt3SX8BZnQc786VjHPK8h8x6FcKJXrI+IpL"
    "UErDtgLZ/Ed846vQvxkwNa7UJFBLfxFuIuXS34TzfAc2viIt/aVgfIWmlGYYyc/40xE19Osu6S+VVqgdKzJ6n8sYK13yg7MiSeKc"
    "bOmv9fGApFKaMs4BvvMgZHyFxuqeNb5Cyn/EmNEJFeou4yu6+Y9M+safhlvGSlickz5WusTz3Q5YuM0k0G2JH54aKxF9jIHHLPut"
    "kNjSX8WU6D7jK6LS34zCsxljpUt/xMc5x9Akc4qCJf1FupmUG18hSX+JPXMT1PiKkWgFstJfwOpKgPxHYOmvtYMNSmMlpyv9BRwP"
    "qBtfOZokAtGvu8ZKiGmd9FdfClpBqUmgXekvBv2qoESyxlcqpb9U55rS6JcrML7K6DWGMVa67CdJz1yOeG84OjH6rr8EnrmcO/wN"
    "KNXFZMrZlLWCa6W/6nAOkH51/qN0trZ27XX+ZlAaKzHoF2ms9LDxFTGTQAVjpYeNr9Q5OUkZK2FxTqVSmtGR/mJORsgaX5GT/iLc"
    "C1jGV8pwLqPnWYyx0uVT0KS/LqJfJJwTKpXqJslkN/70pvTXJfmPUnyMFbcC2fxHudLfSABWjXNYxlfeNQlULP2lYHylziSQrPQ3"
    "gcdKW+8eUCb1QDjHVFWXDZxTL/0FbAVAnAM1vuKQqbyMnM0hOM4hvZABpl93GV8BJBc4W9IhJmcDbAXPSn8xZnTQtzUh4ys0dxKU"
    "FSCMKYqDqZJgdRmYYyXic0cbX0mYjkg3vkIaKykkfnAc+tVjJQXjK9rSX8BWkJ0rTsH4ikorcOA3niSdnKiulvsLRjLGylZOV1dd"
    "SDhndyi1e6Ri6S+s8VWCSn9p5D8qlbMRkP5SMHNRI2cDvBcMt3m+SzQJhK1x6tJfCsZXaP2erOc7zbES9kjcsRJyzCKBcy40vuJq"
    "KREQ52DpF87JSY7xleMOptz4yhHOATk0iLWCv/swxljZqpmKcM5+rjjMBEGy9BfwXlCa/2itMGJyNsARn6zxlTw5m7pWkJIrbmcu"
    "Lj4HNrA6KCbOSTK+SizpLwb90sA5Lf1FwTmksRKyFewaX6lTSsM2JznpLwXjK1msDodzHH61nB79wrYCJP2Cnpis9BdyRkd1k2Sy"
    "cjY30a/n5GyALep6MxcqW5+gGl/ZA2B3SX8Zzs1PYKxU+uqLhvQXZ3IuF+e4vMQPd42VUnCOI3RaajhHUfoLTb+w5yZnfIXQFRGN"
    "spXPP5GMrxJgk2QpxldcUv9w2ybJ3jS+Evqem4yvuASlNGwrkM1/VGR8FRrJNMdKO/1U7quvrndNZIRjw/Pn2aZf6dLfhPN8Bza+"
    "Ii39pWB8haaUZhjJz1KhQSL9ukv6S6UVtPQXuxU4zBRFYnXBDstek/5i0C8aq6tX/7kr/xFjRidUqLuMr+jmPzIaG38mg3Zlpswy"
    "RNZYSZx7z/D5nd9aI2EK0l8M+oXGOa5omHDvWInoYww8ZtlvhcSW/iqmRLLGV7KlvypagZb0F2dY5iRT6xlZ4ysk6S+xZy5VMxfI"
    "5pcn/aVgfMXBT68K53CvV4rxFce7c+0CMA79kpX+mh3pFu61SsK40l8aTyyqiR+cxqsv3FZQahJoV/qLQb8q+ISs8ZVK6a+sVoBL"
    "5QWmX05yk2SZb0yE7g0s6S8FH2Op0l/1xlfy5GzKWsG10l91OAdIvzr/UTpbW7v2+OUZMu9SW8dap1+ksdLF9GtKwoysSaCCsdLD"
    "xlfqnJykjJWwOKdSKc3oSH8xJyNkja9kSH+Z4nsBy/jKcbFKfYxVSH8xqgsJ55Ber8h95kqV/qrBOUrSXwrGV3JxjqL0l7bxFQHp"
    "b20kA938FIyv4MfKrnf9yDwUQQbe8MJ5grMBCsZX6kwCyUp/E3istPXuAWVSD4RzTFV12cA59dJfwFYAxDlQ4ysOmG8FmCsO+8yV"
    "anwlNB5Q9TEGbAXIDga6PEFI+ovWCnA4x2lJfzFmdNDPXELGV2juJCgrQBhTFAdTJYjqMoDGSoYzplj/mZp+LWPwb74lYHyFNFZS"
    "SPzgOPSrx0oKxle0pb+ArSA7V5yC8RVKK7TsMw6BfhlOdQn9bncZXyFJfzGqCwnn7A6ldo9ULP2FNb6iKv2F/DFkN/5UKmcjIP2l"
    "YOaiRs6GfS8YEPTrLtc7a5ToUfo9zcDf2J4kwo+VsP2erOc7zbES9kjcsRLs8UsF51xofMXVPrEAcU6u8dWexd+D0i9njGX0Pocx"
    "VrpkoiRKTIhdf+nZHILhnP1ccZgJgmTpL2ArKM1/tFYYMTkb4IBA1vhKnpxNXStIyRW3MxcHkrMZUmucrPEVTyD6DWNgIPqlgXNa"
    "+ouCc0hjJWQr2DW+UqeUhm1OctJfCsZXslgdLgOUw6+W2/kZGYVjGWOlSydB0C/ygABJv6B3LlnpL+SMjmquuDzjK2Wt4FrjK3Vy"
    "NsAWdb2ZC5WtT+QbX4WG4ezmpyD91fTrlIFVUmICeL5zeYkf7horpeAcR+i01HCOovQXmn5hzy3D+Eo1JSJKf+3/roxeoxljpcsn"
    "wxQbUnxGwSjGWOmKqQ7uDZI4B5srLsX4SpaROgXjKzU4R8n4Suh7bjK+4hKU0rCtQDb/kZLxVejBhvKx0k4/RXv1lTj0a42BwW/+"
    "hPN8Bza+Ii39pWB8haaUZhjJz/jTETX06y7pL5VWUCf9da2TE+TwGfWP/h4jGGNlK6fbOo1Hja9ISH8x6BeN1T1rfIUk/cWY0QkV"
    "6i7jK7r5j4zsxp88HIBlj5XOKoRLuHESNdxmEui2xA9PjZWIPsbA8zv7rZDY0l/FoypZ4yu41Tng5GdG0slJ9mImkvEVWCv4uw9j"
    "jJWtmikD51wg/SX2zE1Q4ytGohXISn8BqysB8h+Bpb+AXZEzFtUES7XxlSTpb91ItOXfYHQxWQR2l/EVJ5v4wcm++oKnXzUmgXal"
    "vxj0q4ISyRpfqZT+ymoFsvTLSW6SDNsKLpD+UjK+gm0Fzh3+Bse3oHLpr7JWcK30Vx3OAdKvzn+UztbWrt2m+s/AHysx6Bd+rExM"
    "+jVjYOXGV0hjpYeNr9Q5OUkZK2FxTqVSmtGR/mJORsgaX5GT/iLcC4A4B5trrNTHWIX0F6O6kHBOqFSqOfBSpb9qcI6S9JeC8ZVc"
    "nKMo/aVtfEVR+lsnDPGbn4LxlXKTQK8GBeMrdSaBZKW/CTxW2nr3gDJWAuEcU1VdNnBOvfQXsBUAcQ7U+IpDpvIyohpdQJyDfSGj"
    "3scYn0+k5Io7W9JRLv1Fuxc8K/3FmNFB3wuEjK/QcA5lBQhjiuJgqgS78ScPB2Dlnu9CP1PTLwUuJmASqHqsjPrU1WOlVPqVNFYC"
    "0S85Y17pueIUjK+otII64yt87oJ8X4DDJ5ykUpqRlf5SML7iuNXFElb6S8H4SrGcjYD0l4KZixo5m6R7oW7ZBg3Pd4kmgWaRyPnP"
    "wejym2/cJv0l7PlOc6yEPRJ3rAR7/FLBORcaX3G1TyxAnNPGVzKHZfjqcoRzSA4NiPeC0lxxGJiSLP0FvBeU5j9aK4zSJsmwNw5Z"
    "4yt5cjZ1rSAlV9zOXBxTzpaMVeNkja/k5aZ6IuRJfz3i+c7JjpUqpb+QrWDX+EqdUhq2OclJfykYX7kP5zj8ajlQdZEzvkJIfuYU"
    "7mx86S/kjI7qrlryjK8E4s6nHtWTx4SKFx/5u+MZnVfkbIBsjZz/mIzQNnjSXwz61SHr+ZoAnu9cXuKHu8ZKKTjHETotNZyjKP2F"
    "pl/Yc5MzvkLoiojSXzI4xxG7BRWck71NFMCMjuPdufZndGqU0hp6EznueOyeeDAMOiyTzX+kaHwV9eBkmWOlnak0vud717sm6ruX"
    "MdblN19vfOGCeDWmPd+FOr5ynIMeK2FbgaL0FxrnOMq5AfoTWeMrROkvlVZQJ/2lgHMyWgHI+IrJqy7YYdlr0l8M+oXpUJp7dUSD"
    "4RcfeQYF56jmPzKyG3/yGAAsZax0ViHuGis9EWRNAt2W+AF981OwScCgX+D5nf1WSGzpr2JKJGt85RHpr6z2lL2Lj4pNkmF/MFHj"
    "KyTpL7FnrvgURXOvDgskfPcpEn70GbCBlWr+I7D0F3BAiH54snLjK0nSX02/UukX7YlFNfGDk331BU+/akwC7Up/MehXBVWQNb5S"
    "Kf2V1Qp06ReuEmSslis3vgI9MS0fY6nSX/XGV/Kkv1yjrw6nJPzo3dEx2Av5j8ClyzJzMUDHSgz6RRorNf3izb6US389bHylzslJ"
    "ylgJi3MqldKMjvQX/gYTvBAVxlfkpL/S35gopF+lPsYqpL8Y1YWEc0KlUnUglyr91fSrAxKDqUxRYPMfKUp/40cyHP0iGV/pXX/d"
    "xcRoOKc48UOo49OgRLeNlbbePRADCfsnd5fxFYL0lybOgdIvh0zlxYNqMtJf2BcyZH2MAVtBSq64syUd5bniNltBFH2fPC9LTxwT"
    "JP7w7VohBj69FKzczAVpiuJgqgRrfBXvG8noVeNo4qr8TSF8pCazkV2M3m15fobRsjFrnMobpLDjJ9mxKrb/WM2uQzW7DrF1gZq1"
    "gZrVZdUHKyigrnLpL4XED45Dv2ivvlwzVlIwvqIt/QVsBdm54hSMr6iIYtQZXwn9bko+xpAdTHl14U6ogOmXhPEVUnKBnSmKRfrV"
    "0JuYEdruVmD4jkfvfvHRZ8V6KoqZixo5m6Tx00LZyTBjpXjyM/RYyaTVeIdm/LtfpkR+vmh7zfUfV8VG35v7J13ZM6lpWvif0pJZ"
    "WjJrXp93bnHm8moYWxeoWbit+qW5Jw9VuoJ+0fo9Wc93wOrG93wnOVbapV/pY6WHja+42icWIM5p4ytHHYzKJsnAOMfp2RyCF+sC"
    "4ytGqxWs0a8V9NXcqyOyM8Qm4Tse/R1jzBoGI+0Sy+GKsle6ejlbMt5YaafiYY2vKEl/OzXnL12U3Km5WGVl+XiWL+mDFdWHKmvI"
    "3/gu8TGGe75KlP5i4BzSWAnZCnaNr9QppWGbk5z0l4LxlSxWJyv9BUx+5lh3LiGcwzK+clys1G2icOVs0B1MufEVs0K/mnt1OCTh"
    "Ox79XTwGpi1nA2RrFfmPhvyxEultBhnUNYlWjfkbl4rRL0WmVYJzVD3fubzED3dJf6XgHEfotNRwjqL0F5p+Yc9NzvgKoStyRjG1"
    "nkmW/lIwvnKX9BdgRsfx7lz7MzpEpbSmXx2wJByNgaFwDueB4C7jK7EBwZkGGJZ+vSv9feispFaNNf2qnjeQNb4iLf2lYHyFaRII"
    "n/zMcOpWOf26S/pLrxVgiiSJc7Klv9bHA5JKaRU457AuJUp/lc/o4tCvKPqmD7xDQ6Ano3zei0IMHG0pOPo6MN38R0Z240+RKUqy"
    "kieWh8bK+NGzNR/RxXDbra3c+Aoa57iiYcLRza80VxzRxxh4fme/FRJb+usdnNPSX0k4x1CrCxjnOMnUetgpigukv8SeuRamKM7p"
    "V0NvIkRoK1uB4SfPyxJhYLr5j8DSX8ABQbDGku2fjKz0lxL9MsbGdjOn35W7az5ccXLFrprdh2oqTrC0ZNYolbdpwjLTea7f6N++"
    "jiEWYfpFe2JRTfzgZF99wdOvGpNAu9JfDPpVQYlkja9USn9ltQJZ+uUkN0mGbQXA5GesbaIo+BhLlf6qN76SJ/2NRb9W0Fdzr4bh"
    "2CQcYym4LgPTzX8ELl2BmQs3BWDlxldIY6Xi3OP+7UwAePKG6ru+PlEd4mx1tIodraopPcyW7axhrJoxltGIj800xucYNXQNsJRL"
    "fz1sfKXOyUnKWAmLcyqV0oyO9Bf+BhO8EBXGV+Skvwj3ApbxleNiAXGOrPQXvbqQcE6oVKre11Jzxe3Tr0ZfHaE9IS4Gx2Rg2sZX"
    "FKW/Nn+XYYt+kYyvlJsEooS/kcmH/11SXR0Pa0sP17y37OQ1H1Rt3ieTgAngnOLED6GOT4MS3TZW2nr3QGMKC3BydxlfIUh/AVsB"
    "EOdAja84sI8xST6RanwlNB5o4ysGklzgbElHea64WCvYo9/0gXdo+tUh2iuidapTnlgoK0AYUxQHUyVY4ytbUxQDsmocTVy9ZnxV"
    "G01STa4hiagoWLn0l0LiB8ehX7RXX64ZKykYX9GW/gK2guxccQrGV1RagQOnY5B0cpJtfIWUK45RXfidzmvGV0jJBQBTlLj0q2FP"
    "h73uEbVroZi5qJGzSXrm2i3bEP4N4snP0GMlU13jYnHkuMn67c97GwZ39a2N1u/Jer4DVpciz3fVY6Vd+lUwVnrW+IqrfWIB4pw2"
    "vnLUwShtkgwp/UUaPx3/HqXbRNk4Vr30F/BesCv91fSrQz4D3/HIXdBDEYcryl7pROVsyQSkvxBPLHrS39rYcZC1aBD+4fDOxufX"
    "pXy8snrW5mq5Gc60cU5Lf1FwDmmshGwFu8ZX6pTSsM1JTvpLwfhKFqvD4RyHXy1XTr/IAwJXdW9IxDmOf7U26Zdqrrg84ytmg37t"
    "oW/l1plKpmsHty3yJFs2ad9XyXlTOwyzwcDRVMGmeuA7Hrnrxcf+4fQ2l7L1iTrjK6HDzY8T2QeYS6kaBWMlbizYVt2jVVLk513T"
    "+f0jkxhLOlDBivdUF5fWFJfWLNlRU3aEOA8rN76SjXNcXuKHu6S/UqasgPQLezAV4ysk6S80/cKem5zxFUJXRJT+ksG5hKZfLCcn"
    "5zM6jlq3Nmd0yjdJtkO/qqDX8/Qb/GlKGDi0Ta3DcPrAO6zvGww3owMqlqLxFcDD0bIUFZZ+CUl/0en5k1Vx/K6aprFBHY1f9Ut6"
    "5rzkqTelfHN9yn0jkvJb0sR6TB9j+JufnvEVaekvBeMrTJNA+ORnpnqccY/xFaL0l0orqJP+Slydk22ULf0cLDGMr0hIfzFmdMIn"
    "E1r+tU6/lVtnavr1/A8UauVonUcwEVr6m1myG386nqIY0JUoVJi7TAJtxrb9NW8tOmn9+E7N+XW9kz68OuW9n6X0bUd4dZuD1i1Z"
    "H2PA0YdsrjiijzHw/M5+KyS29FcxZZA1vvKI9BcD5xhOdQl9ScUmybCtwElWF0OS/hJ75kJLfy3SLwX01UETg4EYWOIUBVb6Czgg"
    "QDwhDUsnIyv9VcS0ovH87JPfrakW/VbP1vzty1PuGppExi4L7YlF1fiKk331BU+/akwC7Up/MehXBSWSNb5SKf2V1Qpk6ZeTNL6C"
    "bQVI4yvQE9PyMZYq/VVvfCVP+ouS+azRV2MwSEeCmAMjpzsBX7sa9Z8BUuHi9Is0VlJwgDSJ6hp273cnnpx28lCl8Hd/1S/p9kFJ"
    "5OhXgfTXw8ZX6pycpIyVsDinUinN6Eh/4W8wwQtRYXxFTvqLcC9wFfef/dIoGF8h5Ypj0C8SzgmVSnJPaSZZ+suYLefn2PyjIVCH"
    "7W5gYRFYev4jRekv5IgUD4CxjK8omQTKiveWnjz3zeP/mHVS1Pb5/wYkZfnUrgKj4Zxi4yuhjk+DEsnmijuS/mLQL0IrIOaKUzC+"
    "QpD+ArYCoPQX1PiK7q6/gM9cqT7GQuMBVR9jwFaQkivubEnHXXI24V1/467a0aRfVT7JCf4D43YGoURoZc9cR+yFaXwFN0UxZE33"
    "Esv4KlocqGD/Xnjy/Lerznur6k+TT3y7unrHwRorl/uLPklUbm5PGV9xHPpFe/XF1fZwdxlf0Zb+AraC7FxxCsZXVFqBLv3SMr7C"
    "oUROUinNyEp/KRhfcdzqYrKTn4mnPXuYgSn/tLi9QjAR2gVyNknPXNAHbnKsP3K45uFSqkbi9xzGlv01W/bXfLSimjHma8j7tOWD"
    "OhhjuhnN0syPH9RB4QowWr+nKv2FrC5Knu8Sx0q79KtgrPSs8RVX+8QCxDl3G18hjUiypL+qc8WBHBoksrrSXHEbx6qX/gK2gmX6"
    "Nc1/tkG/GhR1xOgeMfZJsrgx0h2P3PXiY88hTFGEbj4Hxldk5WyxVoDJGl8Brs7RMJcKHKmZuLb60Z9OjP7X8TcWmvtFZzTiTdII"
    "0C9ZH2O456tE6S/Dufml45zgwXaNr9QppWGbk5z0l4LxlSxWh8M5Dr9arpx+kQcEFxhfOS5Waq44B++v4tVFSc7mrChR9a8W/eoA"
    "7yQ2JehStj5RZ3wldLjAFMWAGiuhJ3HUx0qUW+UEe27WyXlbzf2im6XJv2LlxleycY7LS/xwl/RXCs4B0i/swVSMr5Ckv9D0C3tu"
    "csZXCF2RM4qp9bA45w7jK0q54lKMrzjenWt/Rqd8k+RT4cywV4cOKR0MFkwpGl8h5T+argDD0q+W/grG4h3mquAT1ZIvBNPHGPBg"
    "ssZXpKW/FIyvME0C4ZOfcR9H6ujXXdJfKq2gTvrrWpyDHD5JKqXFDy4rms0Y8+cPQcY5CtJfjBmd/ZNZzH+OEXr5V4e0rnLHI7+V"
    "NP0ju/EnjpzNwB19yJoESmThR8Yk/6JPUqN6Vo9vGiXVee/RGmV3MKyrBFkfY8BZDtlccUQfY6GyMFshsaW/iimRrPEV2V1/GVUn"
    "J8DfJcXHGKkVylbNZIz5uw+Th3MukP4Se+Y6nqJEpp7GWJ3T9KsDioEju5lYFrQU4yuOd+eCzejsVJdhd7bNZEt/AecNcleC2zRh"
    "vx+e9NP/1XvwrOQ+beM8vTs15xflJZnSb8UJQshLAudAEz842Vdf8PSrxiTQrvQXg35VjBdkja9USn9ltQJZ+uUkN0mGbYWQL5Wu"
    "mMoYyygYZfPeiH7+spXTGWP+HiPU4Byg8RVsK3Du8Dc4vgWVy9mARyRNvzqodBskBarz0gkbX4UemWx3oLBOv0hjpcuMrxrVYz/r"
    "afysp1F6uGb+tpqVu2uK9lSXHWEHKmqOVbFGqaxzcz6yi3F1r6SGZmvFc7fKXP5VLv31sPEVlVdfhN6YkB0rqUh/4W8wwQtRYXxF"
    "TvqLcC9gGV85LbZ0+eSMnqMzeo4uXT7ZaSu4Q/qLQb9IOCdUKqXdjCHfF5A2c9GhQ+I8HXeKolT6Cz0iRRyV7GSshM65TAjjq4xG"
    "/IJcfkEuY0xga98f11ZLvqvgcY4rv/kx6BeTEsnmijuS/mLQr4yxUhH9ukf6C9gKgDgHanzF7fb0jN7nlC6Z6OB9gRmmLp2UUTg2"
    "o3Bs6dJJkM9cqcZXQuMBVR9jwE4sJVfc2ZIOMTmb+MFWBMDR8p/18q8O2xFtVyQr+yHd8chvLW2GBDNFcTBVgjW+QpazGQjTPW18"
    "BRwrd9dM3lCt4MSeMr7iOPSL9uqLq+3h7jK+oi39BWwF2bniFIyvqLSCPZVEOPfaqS6h3+0u4yukXHGM6kLCORz6JWF8xXGrC26K"
    "YnPvGR06cCJ+h1QqZ5P0zMXPfzROfSqe/Aw9VjL0Gue4p6+uQclS3l/BHpgoTf6L1u+pSn8hq4u657sak0AupxUS2/iKq31iAeKc"
    "Nr6SOSzDV5cjnANyaJB4LySW8RWFuYQy6S/Ty786iHQhQDkbrPGVS6S/dQGYrPEVSelvw1Tzzw9Vmn++44D9c+08WHPTZ1Ub96rw"
    "fybrYwz3fJUo/WU4N790nBM82K7xlTqlNGxzkpP+UjC+ch/OcfjVckoggVEsJP1SvLOBipJqfGWnWNhccW/J2XToUDczxx3t1Rlf"
    "CR3udIpioEl/MeiXxFjZtYV5cQcqzI//0+QTZ/+76tmZJ5ftrLG+l++BCvbmopMXvVtVvIca/aJNzuXiHJeX+OEu6a8UnAOkX9iD"
    "qRhfIUl/oekX9tzkjK8QuiJnFFPrGWHpbyLkiksxvuJ4d679GZ3qXbXMwlQArJd/dYCEaUeKseeW437tLuMrpPxH80iGJI/EkP6O"
    "yzZMP995MCqp7jxY8+aik28uOpmWzArbGN1b8U7Neafm3N+QNazHG9ZjNTXs8HF25HjNtv01q8tqlu2smbG5uuqkohvUU9JfDPpF"
    "wjmhw6W3AkXpLzTOcZRzA/QnssZXiNJfKq3AgdcMSa7OyZb+Wh8PSNIvwYejnYaUKGfjCu5cHTo8GmrkbLboV7xYiXK2ZIQWIWYS"
    "CCoUGZ9tDO9sDsCLdsRf3q04weZurZ671b13lnLpL73pCNlccUQfY6GyMFshsaW/iieFZI2vPCL9xcA5pItSvosPc6v0F/ZqUaS/"
    "xJ650qW/OnRQmpzjGl9xvDsXbEYHVl3JMCXRGivhca5+CuvSgk/IN64sMN+76GgVW7GrJkHuPwU4B5r4wcm++oKnXzUmgXalvxj0"
    "q4ISyRpfqZT+ymoFsvTLkTZJVv0eRKx4JOmvu3yMpUp/1RtfyZOzafrVoSfhMtja2hVRNL4SBWDr9Is0Vqp8U3h+rvHUufFr6X/L"
    "Th4/qW8uHPoF7fcSja9Iv/pSw+pkx0oq0l/4G0zwQlQYX5GT/lKZjsigX0CcA6RfWErk2NWFhHNCpVLNvpYq/cUKLQDWAdudTDcE"
    "lnTnUpT+QleCtaMM0Kl0gpoE7jvG3ll80uv3rEjjKja+Epok0KBEsrnijqS/GPSrbKzEp1/3SH9p4hyo8RXnJKsLtliyxldkfYwB"
    "Zz6cMcbKiucwxvx5gx0VC2t8RVbOpubG0aHDQ9N1R+yFaXylQs5mOD2nW42vwMbKqpPszq+r9h3T9IvTCnA4xzno1ZI2vlKGc/jG"
    "V7Slv4CtIDtXnILxFZVW4LQ2y8HBOdnGV0i54hjVFR5lq2Yxxvzdh4I1MOTrFQrGV0jJBda/p+lXhw4b9Evjmaso/9Fw9IO5lKoh"
    "PFaWHam57YsTS3bUJOjthI1zXGKfUUO/7pL+2qVfBWOlZ42vuNonFqD0VxtfOepgVDZJtodzQA4NibJJso1j1Ut/AVsBcEbHNSrr"
    "0FwsOgFyj5xN5EjD/twQ1viKmPQ3bhyuZO8tPXnxu1Vzt1Yn2k3DACbnHpb+MpybXzrOCR5s1/hKnVIatjnJSX8pGF/JYnU4nOPw"
    "q+XK6dc9OOesuspWzmCM+XsMh8c5Dj9ASMc5ubniROVsmn51JBzmQs0XoWd0QoejTFGS4avGO2PlmThZzQ4fZ4cra3YdZkW7q1fs"
    "rpm+sbrihL7Z7E7O5eIcl5f44S7prxScA6Rf2IOpGF8hSX+h6Rf23OSMrxC6ImcUU+uZZOlvBKaumOYvGOkvGFm2YhpiK5DNFZdi"
    "fCVrXywKxlfq3El06HAL/VI0vkLKfxS4gGSbU+mEkf5+U1L9TclxfTvJbgWyxlekpb8UjK8wTQLhk58Rhw6l9Osu6S+VVoCW/roY"
    "50qXT8noeVZGz7NKl0+R1H7qpb+SjK+wR3uJ0l+MGR3aFEXTrw5Nvw6LVZD/iChnM5xVCDGTQG2ToObRAo1zsD7GgLMcwFdf8Ikf"
    "ysZKLqcVElv6q5gSyRpfeUT6axPnSpf9xBjL6DUGBZpk4hwnmVoPi3MukP4Se+Zy9OrSoSPx6NeB9BdwQCCw8achXBKtsVLTLwX6"
    "5WSNrzjZV1/w9ItkfIUk/cWgXxWUSNb4SqX0V1YrkKVfTnKTZNhWgDS+YgR+F/ImybBXy7nD3+D4FlQuZ9M7JOnQIREWmUeMr0IP"
    "NuzSL9JYSdr4Sgc6/YL2e4nGV+579YXeCmTHSirSX/gbTPBCVBhfkZP+ItwLEQeWLv2RMZZReLaz6nJ8tYA4B0i/Elgdsrrgce70"
    "VsCDHNKv+meuVOkv7giqQ4frmNb6MKxU+gs9IjnIfzRgqgZsrMSgXx2Y2KPY+EpokkCDEsnmijuS/mLQL62xEpR+3SP9BWwFQJwD"
    "Nb7iwD7GJPlEqvGV0HhA1ccYsBXIGl+RlbORnaLo0OFW+nUwVYI1viIjZzNsTVw9bnylbyc1rQCHc5yDXi1p4ytlOIdvfEVb+gvY"
    "CrJzxSkYX1FpBXXGV0K/m5KPMWQHU15dVn9BWdEsxpg/fwjCE9VdxldIyQXWv6elvzp02KBfGs9cSht/GshjJf5ApZOfFbYCVekv"
    "ZCVQ93xHkv7apV8FY6Vnja+42icWIM5p4ytHHYzKJsn2cA7IoUF58rPqTZIZkvEV0jOXgvGVnv7p0BN50QmQe+Rsjp8LhqWqgTW+"
    "0tJfb9xhWvqLgnNiE3gFU3P7xlfqlNKwzUlO+kvB+EoWq8PhHIdfLVdOv8gDAld1b1jFubJVMxhj/u7DoOmXACWSzRUnKmfT0z8d"
    "CYe5UPNF6Bmd0OHypigGmouOa8bKDc+N03cSY2zjSxNQJudycY7LS/xwl/RXypQVkH5hD6ZifIUk/YWmX9hzkzO+QuiKiNJfZ79L"
    "qvRXMf0CNK7sbaIA6Jej1q3NGR2BTZI1/+pITPqlaHyFlP/o9AIMkZ/pVemvHimRHpmycQ7Y+Iq09JeC8RWmSSB88jNTPSC4x/gK"
    "UfpLpRXUSX/dhXMow2fZyumMMX+PEdCncZfxlbukvxgzOjRW13M6HZp+HRarIP9RtpzNcM9YibYtjR4rsZ5E0n2MAWc5gK++4BM/"
    "lI2VXE4rJLb0VzElkjW+8oj0FwPnGE51McZYRs9RwDjHqb7IBsQ5W9UVdSckFOkvsWeuNr7SoQN+RudA+gs4IFDd+NNg0qS/gAMV"
    "9Fi54fnxCX5LWc5/5mSNrzjZV1/w9ItkfIUk/cWgXxWUSNb4SqX0V1YrkKVfTtL4CqIVSpdPtY1zQPTtLh9j+wNCWfFc0Q6m3vhK"
    "npxN7/qhQ4dcWPSO8VWsyZYBnSTlLuMrPVYKNq42vvLKqy/IViA7VlKR/sLfYIIXosL4ipz0F+Fe4CruvzBMXTaZMZbRazQdnONI"
    "4wzeFAXW+EqK9FfxM1eq9Bd3BNWhw3VMa30YVir9hR6RoPMfDdBzus0kUI+VCquLrPRXAf1KzxV3JP3FoF8XjJXYOKde+gvYCoDS"
    "X1DjKw6Zyssovo1ikn2MhcYDqj7G1g4uK5rNzLcCxpH+whpfkZWzAd4LekanQ9Ovw6kSrPEVWTkbY4yxZLix0m3GV3WP3fD8+K53"
    "fpeYd5WF/GcKxlcch37RXn2hrJYrp9/EHSuRcY6prC5GWPoL1wrqjK9Y6dJJGYVjMwrHli6dhItzsD7GkB2MpFKaqZf+ih6pWPoL"
    "a3zlXelvaut+mtg8HJW7FhLmYhrPXLIbf57+owE3VuIPVMhjZWIqga2qf6lKfyG7InXPdyTpr136VTBWetb4iqt9YgEuZmrjK0cd"
    "jMomyfZwDsihwVErlK2aycy3AkaW/nLQPoNifMWktQLE80TRJskQ6Kvp1/NBpZVhja+8I/21VIwBRL9a+uvh0NJfJJwTm8ArmJrb"
    "N75Sp5RGGyvxhg63GV/JemLB4RyHXy1XTr/IA4ILjK8cFys1V1wRzsHmipOVs1GiXz1lTCgMJjddt93RyeY/opm5GIA17pqxMnpp"
    "ibYIbCn5WbH0Vwr9wj5fFUt/peAcIP3CHkzF+ApJ+gtNv7DnJmd8hdAVOaOYWg+Lcxx2KDFbpzXfCpii9FfOFCVoBO3PGwQs/UWn"
    "XwKbJJNZ0dD0qxlYBe3amy+6K/8RY0YXBsCJJ/1NZAZ2ifQXg36RcE7ocAWe76LF4kt/oXGOo5wboD+RNb5ClP5SaQV10l/X4hzk"
    "8Klc+usunAN950HI+AqN1TmT0MM1/eog1/RkN/50jZkLTyY5VqJtS2Pt2EQwxFIn/aWU5geMcxwh8QNoRJQk/fWQ8ZUU6a9iSiRr"
    "fOUR6S8GzqGBhNl/lq6YmlEwKqNgVOmKqXaK5SRT6x1MUcqKZvvzh/jzh5QVzfEo/cK0Qr2ailhfrVE5+Xn13nvDPmmWX2c6dPLQ"
    "trADkpt3ilvsyYqyRIbApDS/JmGl9OtA+gs4IJDd+NNsimJQGCsdfA/JJJBveP68hKdfTtb4ipN99QVPv0jGV0jSXwz6VUGJZI2v"
    "VEp/ZbUCWfrlJDdJhm0FF0h/ifkYU6dfiKu1Vlq9mora/2lCSbQ4WVFW+78E/Pmq1/+VS38pGF8J5z8aUsZKdxlfnTrSqwysgH5B"
    "+71E4yuvvPoCbAWyYyUV6a/10yvPFSeJc0j6RwD6ZTjVBYBCpcsnM8Yyeo522gr40l/H9ItOjtLxNtaDjcQzN977Ag29OqLBsK4K"
    "KU8tCtJf6BEJMf/xzL8NKWMlBv2izzaDDOwlDN740gRo+pWNc8DSXwX0Kz1X3JH0F4N+3TpWAuKceukvYCsA4hyo8RUHzE1FNL5C"
    "yhXHoF+h8UClUvr0TkhDcVsBsoNxxlhZyTzGmD93oNMWliJn09yrQ5MwAfp1MFWCNb5yjfSXhQCwNr6KV6w3GNiq6JeE8RXHoV+0"
    "V18c9y5VRL96rETCOaayuhhh6S9cK6gzvooapUsnMcYyCsfi06/qZy6nqpQGTH6G9TEGfOeBnyuuuVeHPRLW9YAwgtF45pLd+DPm"
    "FCVZ2dTc0fewpL/R/lDLwF3v/NZt3HuRSpzjEvuMGvp1l/TXLv0qGCs9a3zF1T6xAKW/2vhKXrEY1eUI55w7NJStnO7vMcLfY3jZ"
    "yhkyWoFTbVwOcJM461MCv0ujrw4nGKy9sjDo185c3DvSX/tPrWSwZ4BXpL+xD9nwQpCEedfffEOee21Vl5b+ouCc2AReydTcrvGV"
    "OqW03LES6CTuMr5yH85x+NVyoOoiZ3yFkPyMZXzluFi4XPGyojn+/MH+vMFlxXMg6JfqrloRH9erqRSqr/1FX2hmSZAIs9GOzcBM"
    "W0Yrmi9Cz+iEDqdo5pIMU22ul/4KvUDhjLENL5xvowWA3heg4Zxi6a8U+oWdayqW/krBOUD6hT2YivEVkvQXmn5hz03O+AqhKyJK"
    "f6ngXNyiSldMyygYmVEwsnTFNNFuQQXnYHPFpRhfcbw7F5N+NfQmZoS2uxUY1kvBcqfX7sp/xJjRmUeylv4KnhYCLMj6GAMeTNb4"
    "irT0l4LxFaZJIHzyM8OpW+X06y7pL5VWUCf9pYBzMloByPiKyasu2GEZWfpbVjLPnzvQnzswUDLPbgcDVkpbQV/NvToiO0NsEtZL"
    "wZJRGfoJ7C4zF/ODDZwnKQGcg5D+OgMLpFxxjOqCxjlYH2PAfg/46gs+8QOotSRJfz1kfCVF+quYEskaX3lE+iurPaMUVbp8CmMs"
    "o+dZynCO00qtL1s1iwWNoIkaXzHIKQqg8RUToN/9RV8E/6chQ4e97qGdsZw8BqBteLyy8aflKYqBVTVqcQ6Wfu3kfeMrpWH7PVXj"
    "K2eLCpivvuDpF8n4Ckn6i0G/KqiCrPGVSumvrFYgS78caZNkpeOMY5yTLv2l9woVbIpincvlGl9xAfrVIKLDIglrBiYBi94xvoLJ"
    "f0x2dLLEML4CKxZQKc2USH89bHzllVdfgK1AdqykIv2Fv8EEL0SF8RU56S/CvYBlfMVKl/2U0WtMRq8xpct+slMsoI8xIP06GGfK"
    "Vs7w9xhexwga3cfYbrEh/1lWPMefF9sHC+r1itxnrjX6FUXf9IF3aGrxZJTPe1GIgaMlRXtAEly5ayE9+sWUswHP6ICKFZzRJds/"
    "meuNr4SukdtuAZQnlppccak4Byz9VUC/0nPFHUl/MejXU2OlPZxTL/0FbAXAxUxQ4ysOmcrLiK4lSjS+UoZziSD9hTW+wpH+Oqdf"
    "Db2JEKGtbAWG9xd94WEGlhbqja9cI/1lDgHYw8ZXSNJf62dTnitOwfiK49Av2qsvruAuxadfPVYi4RxTWV2MsPQXrhXUGV8J/W5K"
    "PsaQHUx5dYk9WHDmmxDpTqf/I1Ayz5c70Jc7MFAyH4d+uT36tYK+mns1DMcm4RhLwe5lYMnLv4qfuWQ3/hSfohgq2gYJ55CkvxSM"
    "r9D6PVXpL2RXpO75jiT9tUu/CsZKzxpfcbVPLECc08ZXjjoYlU2S7eFc2YppjDF/wUhn9CuxFThjjJUVzWKM+fOHOipWivGVxIdn"
    "nK/Zpt/0gXdo+tVhsSdE605u1APLol8Hc3HvSH+BpyjJQKO1h6W/GPRLA+e09BcF58Qm8Aqm5vaNr9QppQmMleIncZfxlawnFhzO"
    "cfjVcuX0izwguMD4ynGxUreJ4uD9Vfy0YNJfe/SruVdHtF4RYzU4Wjq0u9aB6dGv0HeU5j8SMHMxVOKcGumvXOMr2OerAuMr2TgH"
    "Sb+wraBY+isF5zhCp/XKWCn0vkCx8RXsuckZXyF0RUTprySci74TEi3jK9zGhc0Vj/6loP2VP2+Qc/rleHcuxIxO068Ohxhsr2vR"
    "R1+S9Ouu/EeMGZ1AJEOMle6S/tqnX+nSX0wfY8CDyRpfkZb+UjC+wjQJhE9+Zjh1q5x+3SX9pdIK6qS/Ep2cZEt/rY8HYLVftmqG"
    "v/twf/fhZatmuM34CuACTFs9UDLflzvAlzvAXAYs0fhK068O5wwsug58sqLsxL7NuuqcjjMK8h8pmLkIFJvsuFh3+RgjGV8h5Ypj"
    "VBc0znHcDopz8yvNFVf66ovLaYXElv4qpkSyxlcekf46ol+BnZBkLWaKv14hmVrPGM57cIiTcYCbxBn92pH+xqBfe+hbuXWmEiw4"
    "uG2RJ3GnSfu+Ss6b2mGYKAOz6OnQpgyc3LyTZmDM4c8rG386m6IYap5Y1I2vHE0SgegXjU+oGl85W1TAfPUFT79IxldI0l8M+lUx"
    "sSVrfKVS+iurFcjSLye5STJsKwAlP/sLRrpL+ltWNJsx5s8forIVOHf0G5Cqy8ENLUS/lVtn1v5P0683fpq9NtX5AmRw2F3GV0hy"
    "NmYKwNr4iknQ1SjDOW185ZlXX4CtQHaspCL9hb/BBC9EhfEVOekvwr2AZXyFgnMKja+CRtDAz1yyxlfWSisrnsviyoA5SaU0s5/8"
    "bB1jFEJvItAvkR8o1MrROo9pZ0tu3kljLMIcWOkzFzH/0c74mSwb59QYXwldI7fdAihPLDW54lJxDlj6q4B+peeKO5L+YtCv98dK"
    "C8OkaukvYCsA4hyo8RWHTOVlbnNywqBfpN4mdzETsBWk5IrHLcJEBkxA+muRfpVzrw75GMyspUZHkwRHS4RumN6FyG88sH5KgtGv"
    "u6S/dqrLsEu/7jK+QpL+Wj+b8lxxCsZXHId+0V59cSp3KSj96rESCeeYyupihKW/cK2gzvhK6HcrU0pHN4KW32QC1VW2aiZjzN99"
    "GNQ9av93QUp/OUirO6NfyNcrVuiXwqqvDoUYbKX1XZoL3TTzrKaZZ9G7LsxnLtmNP4GmKIbUGqcu/aVgfIU216Qq/YW8+al7viNJ"
    "f+3Sr4Kx0rPGV1wtJQLinDa+ctTBqGySbA/ngBwaJLaC0lxxmAmCutVyG87PsflHQ6AO293AtOMdKd9IDYNJ0693pL8YU5TwMOTh"
    "nAukvxj0SwPntPQXBefEJvAKpub2ja/UKaWpjpUgNxgN4ytZTyw4nOPwq+XK6dcdxlfA1cVkS3/j+WBJNb5yXF3Kdv2Nu2pHk35V"
    "+SQn+A+M2xmExMDUguQ6MCwyeNXMhZsCsFelv3KNr2CfrwqMr2TjHCT9wraCYumvFJzjCJ3W02MlkPQXmn5hz03O+AqhKyJKfy1F"
    "cAOkjF6jEU4FaXwV9seyldMZY/4eI6jgnOxtoszo2tQHi8N0/aD615czQBr9iuJKLe1QXvv1MANT/mlxe4WrTaFpMLC78h8xZnTO"
    "Zs+cJXta+muffqVLfzF9jAEPJmt8RVr6S8H4CtMkED75meHUrXL6dZf0l0orqJP+uhbnIIdPkkpp2GGZrPQX8BaLKMA0/9kG/WpQ"
    "1BGje8RwxopmiBUWR8o30rHCIhPK8x8pmLk4cHfijEXVAMPSrxofYyTjK6RccYzqgsY5LrWDAnUwpbniSl99cTmtkNjSX8WUSNb4"
    "yiPSXwycY6jVBXywLOmvsA8WUeMrJOkvlzPOiCagatGvDvBO4oosaKZ4EZhC/iPGjA4O1CzQLxMxwfKq8ZWjSSIQ/aLNcqgaX3HA"
    "TAYuf0yhYHyFJP3FoF8VlEjW+Eql9FdWK5ClX05yk2TQVihdMZUxllEwCuDewJL+yja+MpMBS5X+2qbfwOpgFnR/DP62Eq7OU9VB"
    "P3QHQ35cu8v4CknOFnWQNnBxzgXGV8p0Neg4p42vPPPqC7AVyI6VVKS/8DeY4IWoML4iJ/1FuBewjK8cF6vUx5gjjTMwNYa8STJE"
    "aWdkwJzenm3RP7aY/xwj9PKvDmldhZoXNCHehZWzAc/ogIqFNXNhMQDY9cZXQtfIbbcACp+oyRWXinPA0l8F9Cs9V9yR9BeDfhNp"
    "rCQr/QVsBUCcAzW+4oC5qYjGV3aKLV02mQV9sKQaXwmNByZ/jOKDJdfHGPCZy2Xcj85ypzjO6U0+jUw9jbE6p+lXBxQDR3Yzt2RB"
    "e4h+3SX9tT/8hT3WDHtjpewnlnrpr/WzKc8Vp2B8xXHoF+3VF6d1lwLRrx4rkXCOqawuRlj6C9cK6oyvhH43OW8PoA6mrLriyIDJ"
    "Sn8FiqCbK+4cZnTo0N1GEv3CFkt2408E6W8UAAascerSXwrGV2hzTarSX8ibn7rnO5L01y79KhgrPWt8xdVSIiDOaeMrRx2MkgAb"
    "ctdfNeNn0AcLCefCZcAI9OvPHQhKv6cisHoBiy8DVv7eSocOHXRw2F3SX4wpiqXHmoGCcy6Q/mLQLw2c09JfFJwTm8ArmJrbN75S"
    "p5SmOlaC3GA0jK9kPbHgpL8cfrVcOf0iDwh1v2Tmg6Xc+MpxsVLBTcz4qqxkHkJ1IbqT1KupiFtotPxnvY6nw3ZE6zxWrLC0DBgH"
    "Gbxq5mLpYAMe59RIf+UaX8HOchQYX8nGOUj6hW0FxdJfKTjHETqtt8dKDneDuUP6S8H4CqErIkp/leOcu4yvKG0TBfnGE8nzDYl+"
    "oxarVZc6SIXukFLoFyn/EWNG52z2zGMAsBekv/bpV7r0F9PHGPBgssZXpKW/FIyvME0C4ZOfGU7dKqdfd0l/qbSCOumvxNU52bv+"
    "Wh8P4hcbxQcLk35hh2WOU6zzdx7RpyjWsqDt06/10Mu/OnQXIky/4gW5xswFUvobAsCw9KvGxxjJ+ApJ+otRXdA4x6V2UKAOpjRX"
    "XOmrLy6nFRJb+quYEskaX3lE+isL505/u3T5ZMZYRs/RVHCOq5c0l62axRjzdx+KgXNlRXMYY/68wWB9JuTYYBZ0UAas2PhK2oik"
    "Q4cOt8Ix7Y0/MY2vQv9oQI6V1I2vHE0SgegXjU+oGl9xwEwGrmiYkIlz3Ml9pdzHWAUlkjW+Uin9ldUKZOmXk9wkGbYVII2vkPoU"
    "BR9jnFbg3OFvcFz5HK8pTTWZeu1OB0iYdiQrMmBScWD9FGKE6y7jKyQ5mwD9MjMXaA8bXyG6SijGOW185ZlXX4CtQHaspCL9hb/B"
    "BC9EhfEVOekvwr2AZXzluFhAnIv5pdM+WCMRfqe7jK9kS3+RnrkRWdAw0l8dOnS4JmDlbMAzOqBi8Y2vQo80YKpGjfGV0DVy2y2A"
    "widqcsWl4hyw9FcB/UrPFXck/dVjJQXjKwTpL2ArAOIcqPEVh0zlZUS355VqfCU0Hoj9rrKVMxhj/h7D452GUivIyhX3RWyGZHuK"
    "AtTGmn516AAONcu/gOOna6S/9ivBymPNgHzAy8Y5JOmv9bMpzxWnYHzFcegXzcmJ07pLgegXc5PkBBgrpeeKUzC+otIK6oyvhH43"
    "GfqFPZjTUkqfkQED4tzpL5UVR5MBA9wLAZPNkCRKfzX96tCRiPSLNEURe4ZTm6Jwa3NggxLOIUl/KRhfoc01qUp/Iad61D3fkaS/"
    "dulXwVjpWeMrrpYSAXFOG1856mAoSunS5VMYYxk9z4IedK1Lf+nZHIIXy0GL5QA3ib0+JewFDToiaQGwDt2dSNKvu6S/GFMUocda"
    "nb8lO31iuUD6i0G/NHBOS39RcE5sAq9kUmjX+EqdUprqWAlyg9EwvpL1xIKT/nL41XLl9EsO57iE6mLQTk6SJ4Wg/VW8uri8n6tD"
    "hw6PoC9TnP9IxczF/rCc7KjG1Uh/5Rpfwda4AuMr2TgHSb+wraBY+isF5zjKMOHlsZLD3WDukP5SML5C6IqI0l9nv0uq9PfMEaUr"
    "pmUUjMwoGFm2Yhp6K7hY+gtAv7V/CJTM8+UO9OUODJTMl3cv6ORnHRpBEzEo5D9izOiczZ5FSjOoPLEUG18J/QgaPsaAB5M1viIt"
    "/aVgfIWmlGYYyc9II7ty+nWX9JdKK6iT/krEObhccehGcFRsHR8sWPrlrKxoFmPMnz8Ug37ryoAhXviCTlFiR2D1QsaYL6efpl8d"
    "OnQom6IozX+0S7/cFIDd5WOMZHyFJP3FqC5onONSOyhQB1OaK6701ReX0wqJLf1VTIlkja88Iv3FoF+GWl3WvqRik2TYVkAwvoK5"
    "WkB1FKDxlcw3Jjp06KDGtMAzOrFnOM7vkEe/zP42SNSNrxxNEoHoF41PqBpfccBMBq5omJCJc9zJfaXcx1gFJZI1vlIp/ZXVCmTp"
    "l5PcJNnakVZ9sFwg/aXgYyx1tdz0NwSTn325A0AvkMv8uTp06EhI+nVB/qOtWUDUvyXb+Q0uML5C0tUQwDltfOWZV1+AraDA+Mpd"
    "0l/4G0zwQlQYX5GT/iLcC1jGV46LBcQ5u/RbtmKav2CkP1wG7HWldLzSyorn+PMG+/MGlRXPdTixkv/MDaxe6Mvp58vpF1izUDOx"
    "joSKlj0vknm6Pcu/dDn9IhSLmP+ogBwN4SLUGF8JXSO33QIoNa4mV1wqzgFLfxXQr/RccUfSXwz6TaSxkqz0F7AVAHEO1PiKQ6by"
    "MqJ780g1vhIaD8Cqq2zVDMaYv/twDKg2kwEDTlEAkgtkSn9Vz4x16EhQ3paM3ChPMddIf+1Xgu3kUwOlxuFxDkn6a/1syqW/FIyv"
    "OA79ojk5cVp3KRD9Ym6SnABjpfRccQrGV1RaQZ3xldDvdpfxFVKuOEZ14Xc6SOkvt9fq5lnQWvqrQ4c7MdidF05740+l0l8hAMbA"
    "OSTpLwXjK7QnFlXpL+SEBRbnAI/Elf7apV8FY6Vnja+42rkmIM5p4ytHHUy2UjqWDBhS+ktATEsvVxxmgiB3k+Rg8rMvux/+w1GH"
    "Dh10GNhd0l+MKYrQYy1+sYbAlbpA+otBvzRwTkt/UXBObAKvYGpu3/hKnVKa6lgJcoPRML6S9cSCywDl8KvlyukXeUCAoN+g+tdf"
    "MBLydwHiXLyi/PlDMFohqP715w1y2F/Fq4uYO4kOHTrcxMDgN7q7zFyAn7kGEP0izTblGl/B1rgC4yvZOAdJv7CtoFj6KwXnuLxh"
    "wiNjJYe7wdwh/aVgfIXQFRGlv7g4J5l+UeZNIX8vWzWTMebvPgy6ujhjrKxotlixkG88nXb9KF7QSPSr06R16NCBNiAo3fgz1iPP"
    "8XhmKOATxcZXQj+Cho8x4MFkja9IS38pGF+hKaUZRvIzw6lb5fTrLukvlVZQJ/2VuDonW/qrgmy4hN+lepNku9Jf0SmKk8oPyYLW"
    "TKtDh4xwySKwu8xc1Eh/4wIwBR9jJOMrJOkvRnVB4xyX2kGB3hcozRVX+uqLy2mFxJb+KqYMssZXHpH+YuAcw6kuoS+p2CQZthW4"
    "4uqKmgUNKP1FnxRSfEmiQ4cO8vQr9gzHGYEU0y9j3BA/tYNRFcX4ytEkEYh+0R6EVI2vOGAmAwe+WSniHHdyXyn3MVYxzSJrfKVS"
    "+iurFcjSLye5SbLjI0/7YI2yh3NWmsvfY4TTq42+mBkzC9q+8VUwCzqKDBjnmcu5w99QG4HV8xljvpwBMPdexMenF4H7CherQViH"
    "jkSnXxfkP9qaBYgVazgbKykYXxFzlVAg/fWw8ZU6JycO3JwScE6xSSAV6S/8DSZ4ISqMr8hJfxHuBSzjK8fFKvUxjvs7y1ZOB6jc"
    "KH8PyoAhqstuK0iR/ip+5gJKfzX96tChURn+gcvcYnwVerAha6xULv2lYHylSCnNCEt/FdCv9FxxR9JfDPpNpLGSrPQXsBUAcQ7U"
    "+IpDpvIygjIkeJwD/CZZH2PAVnDWwepkQXPQFz/oOxtr4ysdOnSgTVFwpb/2hz8Omv9oSHpiqZf+Wj+bcukvBeMrjkO/aE5OnNZd"
    "CkS/mJskJ8BYKT1XnILxFZVWUGd8JfS73WV8hZQrjlFdMDgXKwuavPFVYPUCxpgvpz90Bzv1aWDNIiaQBa1ZWIeOBKdfsWc4tSkK"
    "h976xMDHOSTpLwXjK7S5JlXpL+TcBxbnAI/Elf7apV8FY6Vnja+4WkoExDltfOWogxEyvipdMZUxllEwCqCxI2o/mAUdRQbstBWi"
    "bIZELlccZoIgc5Nk2HtB068OHYlOv9JnPiSlv7XfMGyNlRSkvxj0SwPntPQX6+aXjnOCB9s1vlKnlKY6VoLcYDSMr2Q9seBwjsOv"
    "liunX+QBAcf4CuBqAXFOaq641SNPZUHnDkSoLhnuJDEXgTX96tCRKAhMcYpCVfpb+41k5LESyceYmBhMgfGVbJyDpF/YVlAs/ZWC"
    "c1zRMOHesZLD3WDukP5SML5C6IqI0l8yOIdgfEUO52BzxaUYX4G8TwqsXuDL6e/L6R9Mh3ZMv24yvkpt3U+ziYejctdCXQluYV9X"
    "bPwZ65GHI2dLxp3lKDa+EvoRNHyMzcLXomn/Xjm53dpnd+3QtlV6K39zX4umaWmpqfVSkpOSjlVWHjtWeazi+NFjlccqKveU7dux"
    "OxD838495Zu27dm0bXd1dQ30JEE5zgkd7gLPd3zpLzTO2Ror27dO7929S17Xdu1ap7dv7WvbskXjRvXrp6bUT0utl5JccbzqWEXl"
    "sYrj+w8e3bYrsGPP3q07AyvXbF1StKl8/yG59Osu6S/D6eHCxaqT/roW5yCHT5JKaWcHlxXN9ucP8ecPLiuaY+99gY0jnSU/U9ok"
    "WaOvDsxW1hismH5dY+ZCQ/pb9/BkGj7GSMZXjqS/2xd/1KJ5E+u/4b+f/XTT758BxLm+PbMuHT/snJH9crq2j/GlhvXTGtZPi3HA"
    "0WOVJeu2rlq7uWjNlqK1mxevXH/w0BFllGitK2+b/26LZo1hR4vK41XHj584WlEZ2HtgT2D/jt3lqzdsX7Nhx6KV68rKD8C++to2"
    "502h63/vi+k3//FlkFYoX/qf1Hop1k/9+vs//u6Jt1DHSl/zJucOLxw/snBQ72x/i1j3VIO0eg3S6jHG2rVK755Vp9tv2RmYubDk"
    "u2lLJs9ZeeRYpSj9CsWW6S+3aNZI9Fur1m4b8rNHor5ssoZzbVs2X/3DMwLN99GUu5/6n/U+s2XqP1o0bcSUxuS5xRff8YJUVqcl"
    "/TV/2VW6YmpGwaiMglFBPbD465WYjscrp/t7jPD3GHF6VyTI0b5s1Ux/92H+7sPKVs3CxTkE6W9ZyTx/7kB/7sCyknl49BtlERig"
    "FQJrFvmy+/qy+wbToWN0ME2/OjCaO0EYeM/yL91Jv0IDDDl3Eo6Z/5iMQ79IxldC30QyvkKpgtD3Ban1Uq6acNYdN0zIzewAch0N"
    "6qf2KejWp6Bb8J/V1TWr1myas6h49qKi2QuLd5ftjTOtA8xkUPoKO7VeSmq9lMaN6rf0NcvP6hj6p3Wbdk6Zu/yz7+fOWVJibbVc"
    "UuIH7Zf+cS4uOSnpvLP63PyzsUP75hqG01/SsY2v40XDrr1oWEVl1ffTl772/qTZi9eINAv66lz3rPZXjBv4wbdzbdMv/jjjnuAk"
    "N0mGbQUXSH8pLGbitAK3fmWOlNLBLGioaY3t1yuafnVoBvbM01Hk7nZB/qOtWQBA/mMyCv1iGV/JcJVQ05tPX9iFZw968g83dm7f"
    "Cu9khsELcrsU5Ha55brzGWMffDXthrufFel/ynPF4aNb5zbdOre5+epxO3aXv/be9//+cNIB80VyuTxJetdfHvtdw00/G3v7z8e1"
    "bdkC/BLTUlMuPrv/xWf3L1q37W//+vrTifNramqs3mDI8eBtF386cUHViZOy6NejqIxlfOW4WKU+xiqkv8p7HGeMlRXN8ecP9ucP"
    "LiueI/31ityZj60OFrIIvFjTrw7NwOBBbPkXY0YHVCx546s6NIQwViqX/iLVOMNqSM4YY00aNXj7H/d+8MqDqPQbGb7oad6c6Go5"
    "YrRtlf743deunfraXb+aUC8l2fHNj1Qlyuk3Vlw2btCSr//25O+vwaDf0Mjv1v7tp2+b+t4jgwqzYk4pkaS/JtGxrf+Gy0aSvBfc"
    "Rb8k+USq8ZXQeKBe+htMfvZ3H6p4lmOLfoPJz/7cgc78RKJnKVvcENjl0l8dOjT9SmJa10h/7Q/gSMZXZgAMjXPY0xHpxldo9MsY"
    "Y6xda//0T/9xxQUjCN1ksJskK8A5+9GoYf0/33Ptgi+fLcjppOnX+liZkd7001d+//bTt3ds45fWWH27d5n0zoPP/OG6tNQUmEpw"
    "VsH3/t+FDeqnSsE5Tb9YOCdShZCNG7IbMIz0tw7mndoNeDh0deHjnBTjKzsHc7hiIarLl91H1R2vl38TPLzaAbT0V2BEcon0ty4A"
    "U5f+yjO+UjDX5Kx9G/+Uj/6W3bWdhwYNF9NvbXTr3Gbah09ee/Eo2fSrvL1sjZVjh/ac/9lT5wzrpeQH3HzV2Bn/eyy3a9uIS5YN"
    "nxnpTW6/9mwUnPM8/cLyCS3jK0dfAnJokEiJ0LniweRnf95gQlMUjt3DBU4gkvysl5R16LCEvm6mX+mv3d0j/a2NZDdIfzHol8bs"
    "jbPGDet//sZj7Vr7Sd35EqW/pCO1Xso///LrFs0av/DWV/J+Cen3BeYX8KvLRz/74PVJhqHwyvIy201+96Er73x+5qIS+/QLUcG/"
    "vX7cGx9N3XvwMA05hkfh12XGVwjJz1jGV46K9XcfWlY0S2JXADC+YowFSub5cgf6cgcGTnlBA++qFbIh8EKEW5/rUURHIhCpfkRC"
    "Hif8gt4j0t/aMCBbBrBtuJSqUduROWOM/e2hm/PqOhJ7in49MeN/8t6fX3fJKJHfQWOTZPiR1/wCHvj1pc8/fINa+g1Gk0YNvnj1"
    "9xef3Z/ZsyIAquDGDevf/avz1JzbvVBNNldcqvQX1/iqbOUMZpoFDZErbr4HksNiIZP9OE5nUp4rfurI4CKwL6uPRwYEHTp04I1I"
    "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"
    "dUtBdgcbvyaw79Df//0tEfoNxl9e++rycQPS6qW4hn5hBwRaxleOcM6RQ4OSeYPSXPFwxi6e688b5M8bVFY8F8f4igVWL/Dl9Pfl"
    "9A+sXoDUCoE1i2LSL5Lxlfukv3GjZc+LNMeQij3Lv9SV4Dk09qr0185TzLBLv47ePwCNzEirc0i6GquFdmybcd9tVyz69sUlP7z8"
    "l/t+OWZY7/pp9aL3v/CPmjVt9NCdV0//5G+d27cSur6jxyoXr1xn83cpRVbA0u0aX7kElYHGymUlm9/53GZS8Xkje6/45u/33HhB"
    "i2aN4h7cqV3G3++/du7Hj9ujX8bYoy9+cujIMTr0yxjbvmfvvz6aitsbuMLO5S7jKwTpL47xFUCbCRZltggs1fjKcXVJdScxw2DI"
    "t6khi8Beo9+WPS/S9KvbRQf8EzoRpL/cfnUl26VfYmIwQOMrlLmjnUJzurbP6dr+tzdeXHXiZPHaLcuKNqxcvWnLjtJtO8tKy/cf"
    "OVpxrOJ4clJSg/qpzZs26tqpTW7X9qOHFg4b0D3V1uLSxBmLT2+DpE76K30xE6Jjetz4yjTue/q9Ef3yOrfPsHGeJo3qP3LHZfff"
    "PGHynJVT5xWtXLt149Y9Bw4drThe1aB+aoumjbp1bNW7e5fRg7oP7p3FHcDcd9OWvvPZDILvIP7+7++vv3hY44b1ib4HCYmrzx90"
    "9fmDwIv9csrS6+5/QybOSaJf2IdjTJyL7gWNnysO2tH8uQPLSuZBt3Cdb8dcBLZjfFUHTc0XgZE2SWa+rMLAuqVeoixNMMQbKEGW"
    "gtdMetXT9OtsOihb+iuDHJNtnUK59NfFxlc2IiU5qWdel555XVBvo/e/mGbnajluB5VJv66V/iqII0crbrj/lUnvPpSclGSvhNR6"
    "yeNHFo4fWYh0hXsCB3792FuI7wscNO7eA4eff/fHB2+9CKPPcHes+rhL+mt9PCCplIZtBTicKyue588bCPbOw2yKEsyCBmrj6Brd"
    "NYt82X192X2t2WLZrK7A2qW+rEIJPVzTr47EZGDv0C/owxFS+qvS+Co8DICqsVHjFI2voB8ZEn2JnMeaDdu/m7oQLVfcq9JfDxlf"
    "ib8vWLhyw52Pv0WzPx+tOH7lb18I975SnfwceuSL/51UtvdQotIvUmUrxjn50l+rVlh2pb8mWdCgi5k40l/zI6NgMP6bBUjpLwuu"
    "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"
    "YRjeP3qm6en1LM9T9dTp5/n0R5nu0+f0qTqnqr6nnt+vZJIdhoQQEy4ckWp8J6MJJ+fCUeVCiKaTzT966A/xHLd46ZpFb68WQvh8"
    "8uJJY+IPunnbnmj6DUdHx5l/vtT5ZtmAfoCr/p5TXJD0o6IC8GZjflf+cwwAN7e0vvnu++Hfc/Hk0al31/ecoqcf/U6Yfp94+tWv"
    "//C3MfQrhNhdfTg8Tz5mxGC/P30KRo8e/kumjRVCLF+zOZp+o2PBwpU1dQ1CiAljy8Pntbv6o66jDPL7s9K2lVHbD47dXtVzKynF"
    "c691ildHVQxMtvXhj2t+99c3QOm3M/oUBZN/FICi38hZ3PHALz/3zUdefnPNsdpQ94cROfPnTXnpie/cOf+SbleCP+uSyaOEEMvX"
    "bX9n9ZbEV8Kba2rqGoUQE0YPSfgbPjpa+/gzixO21IuWbQybct0wZ1Lshd2nYMq4ciHE2k27D39ck/a89+z/OHzlj64oS345qcE5"
    "W18yy/hK4haX0C/9TcjAQojiIWPBTsbaECWMvsWDR7l4vOLcnSTCvYlyoVn6y8HB9At0twMutSBTc28g/Ipwb2y2MwKrx3zoB2or"
    "lczoAhpfwW1ZMbQsPHM4fcqFW1b9M7rjCsN/dEZlv3OL0+xWioohUTtc+Y+0O7TY/Q4bXBLWSa5c+2HjiZMJN35jyXtzL50shKgY"
    "VhpfCKvWJbbGicwV9+6dD0W/QohjNfWWPoJ49DW47IJRwwcJITZt3b3/0Mcx2720aMW1c6cJIeZfOf3dJAgqhKgYWnL3bVee26eg"
    "vf30D37x5xdeX55ws6aTLQ899o/v/Nvtc2ZNGD+m/L3127bs2Fe199DWHfsam5rjty8fPKDzepg06sO3f5/6eoiIeJtOtjz0m39+"
    "5/5Pz5k5fvzoYe+t3955lKrq7keRUds/+537/2XOzIvGj3novfXbtuyortp7aOvOyPaQt9ig0vOuvXzyuFFDyvr3zc/Lye4ZO+96"
    "Tp+kLLpszeaOdPPwzn7t8e4g2v2SC2F0Las37ly9cacQ8oK+RRVDBowcVjJ+9JCxIwZKKbOyfN/44vxQ48mX3lzTdSX0D09QT58w"
    "/MOFD5+9Arp23O1K6FOY8Ne+u2ZrgtKTUgjR3NK2cNnG+XMnl/U/98LKgRu37ot8fv3lE31SCiFeXLzaSiE0Nbc+9MRL/3HfjXMu"
    "HjN+5ODVG6u2VB2oqj6yddfBE00tanHO+TJRMDClWPoL2DlC0i/kr63Z/UHxkLHFQ8bW7N6EUWFJj5tgHhht5BPvyJV4HtgW/TIH"
    "c3BkFg3b2xjf+CoY5zGUEnqdNV1Wc8X9qP2rQumvzaKB6wiKuyYqpZRZ6br53NxeaY9d3DUNZWmHOb0sXsoFwc40g4OHjib7DfsP"
    "HQn/ozCYYL4rWsgaHZGlXPxZPsC79N1VG1ta2+KzoNds2FZb3wD76Gv+ldPD/3h58cr4T9du2H70WF3fcwpnTb2wMNg7WTlcN+/i"
    "8D9+++TLyeg3HM8seGvnnoP33HbFtImjrpo9+arZk4UQHR1ntuzY9/LiVS++vrxLSh2+HgI2rwfZdZSlO/ccuufWedMmjrxq9qSr"
    "Zk8SQnScCR/lvRffWNHS2m12+pmXlu7ce+ieW+dOmzDyqssmXXVZzPYrY7Z3VrlSygc+P/8zN1+e5Ut1tURSuON3e+RoLVJb+e7q"
    "La2tp+KzoNd+UFUXOoH6lO3w0drDR2vfWrlJCFHW/9yffuuuymElQoh//9x1r769LiwJLi7oHSlDmf5KyE74/sfH6lL80hcXrQlb"
    "Pd8wZ3IEgKWU182ZKIRoPNG8ZIXVFNC/v7qyat+Rz9x06bSLyq+8ZNyVl4zrvJyqDrz61voXFq1JbxoPK/2FpF+SiyQLlcZX2moh"
    "XPZdDDzGGgODKaW7MzCi9Dfx0a3qgVEuDg4ODrOBVwX9Jt04Bn0tce/ZXUJKf5MDsO3kZyX0C9u/SrjdSpFlg/rS7VIKIURWlo2M"
    "waTj4OQHOqO3y7R8KdfWNfzkV09+/+ufjT7HUMOJHz70Jwj6PbtxVlbWNXOnhf/93Qfu+u4DdyX7jt+fdfXlU556bnHCT5eu3Djl"
    "ospevXree8c1u/YdWrJsfYrDb9i8a8PmXT17+IcPLR02eMCo4QOnjK8cPWLQ6BGDbr9x9he+9ovDHx/veqxg63pIdpSSzqNcNGL0"
    "8EGjhw+6/cbZX/j6/0aOkmD7Qf0TbV9jsWCTXZj33DLns7fOTXsica7OZ/88lWDFaZi2sra+8SeP/vN7D/xLt0uusemH//cMQKdk"
    "+UdVH/rkvu/+dtGT3++V3bO4sPfI8tJN2/a5vBIif506lWq97g+27dt74Oigkr5zZ4z9yW+eb25pE0JcNHLwgPP6CCFef2dDfEp/"
    "CpzbsHXfhq1/6NnDXzH4gmEDzx9VXjL5wmGjy0tHl5d++rrpX/jO7z7qfJbhalUt1TgHK/1Fp18CiyRLjLLv/JdlBgarhSgG3qKS"
    "fiMMHAbg4oEjavZtt3xCTL8cHJ6nXxedCKzxlUzKvUKIUKeDD4BXrkty9CO1lcDGV/Skv2cHzV12qU/+/dWfPPxn57uVEfDrzMN8"
    "8h+v/eThv0ANWOq75i1L+vdNtk1J/37hf9SFGnDGjvY2f/bldz45Xn/vndcNH1bW1nZq1brNv/ztPxO6c7n5HTMmj04h/oyJG66c"
    "ngyA127Y/vu/vvbbn/177/zcX/7gX//rZ39c8MaK1D+g7VT7pm17Nm3b8+wr7wghLp85/uffvbdsQL8ff/tzn7n/wfCGNV3eS08+"
    "9+ZPf/2Mg/JtO9W+adveTdv3Pvvqu0KIy2dc9PPvfqGsf98ff+vuz/zbz5Nuv23vs68u69r+82X9+/74W/dEto/4VOckMioTQhQE"
    "E+TDZ/l8d9/SSb/Pv75y8bL11QeP1jecaGltC09y5uZkr331/xQ8XklWXM+9vvKTmtC9n55XMWRAW1v7qg3bH/7DSwc/OgYl/bX4"
    "QU1d4869H40ZXiaEOP/cok3b9gkhI1fCUy++89PfvmD9N0g7LfWCxWv+/XPX5uZkz5k+9qU31wohbpjbKQl+YdEaB8dsO9X+4Y79"
    "H+7Y/9wb7wkhLr949E+/eUfpBef8+Ku33f2NRw0zviIh/cWgXzRWl2C7jaHfmt2bioeMscDArqS/KRl4ZCcDIxhfpfkB+7YVDxxR"
    "PHB4GgZm7OXgYPp1R4m2t5SpudfObmGNr+KGKD539KukxAGlv7D0K4UQYufu/adOtQshLp0xMZ3di6Xdnt3h9Akpdmh3dqNqz4Gw"
    "g/HUCaOTLSI679LO5UO3V1U7WMLL2lb2rpl3V33wL1/8wYWX3j1p3hce+O4jZ+kX7uaPLP9rJcqHlAwfWprs0w+27P7M/Q/W1jVk"
    "+Xz//c3P3n7j5bZuzzfffX/5ms1CiAljywsC+eGbv2rPwc7rYdqFKS8wq4kfby5bv3zNFiHEhDHlBYG0sm355rINXdsP69xeioiQ"
    "eMD55yQ8zLTxlfH7uuC8PoXBfCHEq0vW/NdDT65Yu/Xwx8ebTrZEVv2pGDxAYTuTOJat2fLprzx00VX3T7nhq1/90e9t0q9raOqK"
    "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"
    "L79139cfrKmtT7ZBQ2PTT/73Tx9s2WXxBzz/ytv3ff1nNckXJm1obPrJw3/ZFNmhteL6rwcff+aFxWfOJLaCrtpz4PYvfr+2rkG7"
    "9FfFExMpRgwrKx88QAhR33DiTQtz6c++sjT8j6gs6KS/trau4TP3P/jBlt1CiJuunvnz//pSeKp54dK1j/35peaW1qTX0mvLHn7i"
    "+bg3l//rf/xfTfKnaw2NJx/89TObtu0J/7nwnXWP/fnlVEd5ffnDvz9rpLRw6brH/pJ6+xUP//7F6Hd+9/TrK9dtjd+yuaX1az/6"
    "/aZtexPWwk9+/Y9tuw4kPMRrb6392W+e1dxWAi5L4w6a9h08+tlv/HrLztiyemHhe//ve0/UJF9CoOHEyQd/+8Km7dXO6FcI0dHR"
    "8cqSdSIqRfnFZPZXSYpr0bJNv/nrorCJdMJ4YdGaX/35dWics/Uls4yvkBZJtsGhKKQMd+d2z4VGot/Ej1fC6Fs8aKTz3bobokTm"
    "fosHDmfs5eBg+gXv2QqKggVFwWBRMJp+Q7UN4RckMgABqZURnR9jZAFQFVJJ0YCe1zsr1l92/Zeunjdj5tRxI8oHFhUEs/y+2rqG"
    "rdv3vLNyw6uLV7TE0EW6A76zcv1lN9x39dzpM6deOKJ8UFFBIMvvq6tr2LJj77srN7y6eGVLclxJFqdPn/7RQ398/pWlN1932fgL"
    "R/Q9p7Bnjx619Q3bduxbtHT1a4tXne7ooEu/0J7vEY59aeGKtq6U5hSDkdfeXP31+27Ly+01beKoc/sUfHI8lPqojSdOfvarP3vk"
    "v78ydcLIeZdMzM3p9cB/PdrS0vbonxY8+ezi6+dNmzV1bPmQkkB+bnNL6+Ejxzdu3b1g4YrN2/cl3Nu77226/JavX3355BmTRg8f"
    "VlpU0DsrK6uuvnHLzupl73346lurW6J4o6Wl7dG/vPTk829eP3fqrKljywcPCOTnNre2Hj5yfOOWPQsWrty8o9tRWlrbHv3zy08+"
    "t+T6uVNnTR0Tt/2qzTtjf9Wp9vYv/cf/3TDv4uvmTBk66ILsnj2OHqtb+f62J597c/+hT265ZmbCWmhoPHn7l396y7Uzr7hkwuDS"
    "83r08NfUNWyr2v/iwlXvvPdhQtUokbYSsGu56p4fjRxWOrK8pHJoSd9zCgoCeQW987KyfCdOthz5pG7HnkNL39v87potp0+fSbi3"
    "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"
    "cBb07E+7kgFTkv5SML5S605CSfqLNaLj4OBwwb1CiMceehoc53DoF0D66wh6bdCvo7ZNikQp0BSMr5Ckv0p6Jcvh8/lycrJzcrL7"
    "9S0eO3rY/Gtn/eHJlzd8sDPFV/r0KRgyeEDMmxeOLe/Vq2dLS5udQ8ucXtk5vbL79S2+6MKK66+e8evfPbdv/0fJth9RMfDmG2eX"
    "9O8b835+Xk5+Xk5ZyXkXTxlz6lT7V7/9qxNNzUjF5ezc+/Ut+tLnbxpwwbnRb+bl5eTl5ZzTR5SVnhd+57s/+t3hj46RqmsiAXXJ"
    "ARaRlGLu7ClXzZ2al9etVc3Pz83Pzz2vX5+pk0Z9av5lL7+2/O1330e+hWVPn79nD3/v/Nx+fYtGVAycfcmE+lDj4rfWLFqy5syZ"
    "MxQKlsNbYZb0F4N+oSmRkPEVvPSXyGiHg4Oh1yb92rq7idkcChEM5iR8P9TQDLzSgZPnBZ1b+l2csvISRza+0hs5Odlf+tyN3/+f"
    "J1KQ2NRJo+JXiOzZwz/+wuEr3tvk+NCFhYEHvnzbf3zvsYT4et1VM669arpMtzRljx7+rKwsvPJxcO55eTlfu//2osKAiXVNJJAu"
    "OcdF1LOH/74v3DR65JDUXw/0zrv91nnDhpQ88ecFFudjoaIg2Pvm+bNHVAz83R8XNCV/HqSrYDk8TL/AuyVqfIUk/YU/vKtakOqL"
    "i4PDU5xJMB576GnLd7CR0t+E3BtqaHbbi4FKfyPhxy1xXOkvwoMB/Ijktfbo4R88sP/n776usKB3+KOsLN9lsyY8+bfXk313ysRR"
    "iQfTk0dZGTSHDy2lKAj2Hje24rZPXe7z+cIf5eflTJsyetGSNTFfuXLu1OuunhH9TtWuA4vfWrN776Gmk815eTkl/fuNHT102uQx"
    "0ZnMGOHg3K+cMzWafpev+uCtd94/drzudPvpwsLAsKEl4y8cPnLEoLRsr6Wuo+Pr34k1Pxw/bvh9n78x8ufOXft/+sunAL8IdcmB"
    "F9Hdd1wTTb+tradeem3ZuvXbQg0nCgsCkydUXn3FxT16dDZrE8ePaDrZ/NQzb0CVRvwv9/l8+fk5pQP6TZ44cvKEkZFraeSIwV/5"
    "0s0/f/jp9vbTWgqWIwPpF1/6S4DVyRpfqZP+aq8FDg4OGvRLQPobDOYmfL8797pgdWD6lQkBWLv0F3JNKvrGV6dOte+oqn7p1WWf"
    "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"
)

def cloudflare_executable():
    found = shutil.which("cloudflared")
    if found:
        return found
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.getenv(key)
        if root:
            for sub in ("cloudflared", "Microsoft/WinGet/Links"):
                file = Path(root) / sub / "cloudflared.exe"
                if file.is_file():
                    return str(file)
    return None

def attach_menu(origin, stop):
    global WEB_URL
    for attempt in range(18):
        if stop.is_set(): return
        try:
            with urllib.request.urlopen(origin+"/version", timeout=5) as response:
                result=json.loads(response.read(1024))
            if result == {"version":9,"instance":INSTANCE}:
                WEB_URL = origin+"/market/v9"
                button={"type":"web_app","text":"Market V9","web_app":{"url":WEB_URL}}
                telegram("setChatMenuButton", {"menu_button":button})
                print("[V9 TAYYOR] Telegramda /start yuboring va Market V9 tugmasini bosing.",flush=True)
                return
        except (ValueError, OSError, TelegramError):
            pass
        if stop.wait(3):return
    print("[V9] Ommaviy manzil yoki Telegram menyusini tekshirib bo‘lmadi. Internetni tekshirib qayta boshlang.",flush=True)

def read_tunnel(process,stop):
    for line in process.stdout:
        match=re.search(r"https://[a-z0-9-]+[.]trycloudflare[.]com(?=[ /|\s]|$)",line)
        if match:
            threading.Thread(target=attach_menu,args=(match[0],stop),daemon=True).start()
            break
    for _ in process.stdout: pass
    if not stop.is_set(): print("[V9] Tunnel to‘xtadi. Internetni tekshirib V9 faylini qayta ishga tushiring.",flush=True)

def main():
    if not DEMO:
        if not configure_token() or not check_telegram():
            return 1
        if "--check" in sys.argv:
            print("[OK] Token va Telegram ulanishi tekshirildi. Botni ishga tushirish: python main.py")
            return 0
    stop=threading.Event()
    process=None
    initialize()
    try:
        server = ThreadingHTTPServer(("127.0.0.1" if DEMO else os.getenv("HOST","127.0.0.1"),PORT), Handler)
    except OSError as exc:
        if getattr(exc,"winerror",None)==10048 or exc.errno in (98,48,10048):
            print(f"[PORT] {PORT} port band. Eski bot terminalini Ctrl+C bilan to'xtating.")
        else:
            print("[SERVER] Mahalliy serverni ishga tushirib bo'lmadi. HOST va PORT sozlamasini tekshiring.")
        return 1
    with server:
        if DEMO:
            print(f"[DEMO] http://127.0.0.1:{PORT} | Faqat mahalliy sinov; internetga chiqarmang.",flush=True)
        else:
            if not ADMIN:
                print("[ADMIN] ADMIN_ID_LOCAL ni kiriting. Botda /id orqali ID ni biling.",flush=True)
            exe=cloudflare_executable()
            if not exe:
                print("[V9] cloudflared topilmadi. PowerShell: winget install --id Cloudflare.cloudflared. Keyin terminalni qayta oching.")
                return 1
            try:
                process=subprocess.Popen([exe,"tunnel","--url",f"http://127.0.0.1:{PORT}"],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors="replace")
            except OSError:
                print("[V9] cloudflared ishga tushmadi. Windows terminalida cloudflared --version buyrug‘ini tekshiring.")
                return 1
            print("[V9] Tunnel ochilmoqda. Telegram menyusi tekshiruvdan keyin yangilanadi.",flush=True)
            threading.Thread(target=read_tunnel,args=(process,stop),daemon=True).start()
            print(f"[API] Mahalliy server tayyor: http://127.0.0.1:{PORT}/health",flush=True)
            threading.Thread(target=polling,daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n[STOP] Bot va server to'xtatildi.",flush=True)
        finally:
            stop.set()
            if process and process.poll() is None:
                process.terminate()
                try: process.wait(timeout=4)
                except subprocess.TimeoutExpired: process.kill(); process.wait()
    return 0

if __name__=="__main__":
    sys.exit(main())
