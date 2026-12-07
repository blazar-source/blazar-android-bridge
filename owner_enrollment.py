"""Explicit owner re-authentication for native device enrollment.
No MCP tool, bearer-only enrollment, secret logging or direct registry access.
Only the existing peer-authenticated local command IPC can issue a code.
"""
from __future__ import annotations
import asyncio,hashlib,hmac,html,re,secrets,time
from urllib.parse import parse_qs
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route
import anyio
from android_oauth_authority import check_owner_password

PATH="/owner/devices"
COOKIE="__Secure-blazar-enroll"
FORM_TTL=300
WINDOW=900
MAX_ATTEMPTS=40
ALIAS=re.compile(r"[a-z][a-z0-9-]{0,39}")
CODE=re.compile(r"[A-Za-z0-9_-]{43}")
TICKET=re.compile(r"[0-9]{1,12}\.[A-Za-z0-9_-]{43}\.[a-f0-9]{64}")
CSS="""*{box-sizing:border-box}body{margin:0;padding:24px 16px;font:16px/1.5 system-ui,sans-serif;background:#f3f5f8;color:#182234}
main{max-width:480px;margin:6vh auto;background:white;border:1px solid #dfe5ee;border-radius:20px;padding:24px}
h1{font-size:25px;line-height:1.2;margin:0 0 16px}p{margin:12px 0}
label{display:block;font-weight:600;margin:18px 0 5px}input,textarea,select,button{width:100%;font:inherit;border:1px solid #bac5d5;border-radius:10px;padding:12px}
button{background:#183c70;color:white;font-weight:650;margin-top:22px;border:0}
textarea{font:18px/1.7 monospace;overflow-wrap:anywhere;resize:none;background:#f6f8fc;user-select:all}
small{display:block;color:#54627a}a{color:#183c70}"""
def page(title,body,status=200,*,form=False):
    return HTMLResponse(
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex,nofollow"><title>'+html.escape(title)+'</title>'
        '<style>'+CSS+'</style></head><body><main><h1>'+html.escape(title)+'</h1>'+body+'</main></body></html>',
        status_code=status,headers={
            "Cache-Control":"no-store, max-age=0","Pragma":"no-cache",
            "Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
            "X-Frame-Options":"DENY","X-Content-Type-Options":"nosniff",
            "Referrer-Policy":"same-origin" if form else "no-referrer",
            "Permissions-Policy":"camera=(), microphone=(), geolocation=()",
        })

class Enrollment:
    def __init__(self,provider,policy,client,*,backend=None,managed=None):
        self.provider=provider
        self.policy=policy
        self.client=client
        self.backend=backend
        self.managed=managed
        self.action_lock=asyncio.Lock()
        self.key=secrets.token_bytes(32)
        with provider.store.connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS device_enrollment_used (digest TEXT PRIMARY KEY, expires INTEGER NOT NULL)")
    def ticket(self):
        body=f"{int(time.time())}.{secrets.token_urlsafe(32)}"
        return body+"."+hmac.new(self.key,body.encode("ascii"),hashlib.sha256).hexdigest()
    def valid(self,ticket,cookie):
        if not isinstance(ticket,str) or not TICKET.fullmatch(ticket) or not isinstance(cookie,str) or not TICKET.fullmatch(cookie):
            return False
        if not hmac.compare_digest(ticket,cookie):return False
        body,mac=ticket.rsplit(".",1)
        if not hmac.compare_digest(mac,hmac.new(self.key,body.encode("ascii"),hashlib.sha256).hexdigest()):return False
        age=time.time()-int(body.split(".",1)[0])
        return 0<=age<=FORM_TTL
    def claim(self,ticket):
        now=int(time.time())
        digest=hashlib.sha256(ticket.encode("ascii")).hexdigest()
        with self.provider.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM device_enrollment_used WHERE expires<=?",(now,))
            db.execute("DELETE FROM owner_failures WHERE attempted<?",(now-WINDOW,))
            if db.execute("SELECT COUNT(*) FROM owner_failures").fetchone()[0]>=20:
                db.commit();return "rate"
            if db.execute("SELECT 1 FROM device_enrollment_used WHERE digest=?",(digest,)).fetchone():
                db.commit();return "used"
            if db.execute("SELECT COUNT(*) FROM device_enrollment_used").fetchone()[0]>=MAX_ATTEMPTS:
                db.commit();return "rate"
            db.execute("INSERT INTO device_enrollment_used VALUES (?,?)",(digest,now+WINDOW))
            db.commit()
        return "ok"
    def failed_login(self):
        with self.provider.store.connection() as db:
            db.execute("INSERT INTO owner_failures(attempted) VALUES (?)",(time.time(),))
    def error(self,message,status):
        r=page("Подключение устройства",'<p>'+html.escape(message)+'</p><p><a href="'+PATH+'">Начать снова</a></p>',status)
        r.delete_cookie(COOKIE,path=PATH,secure=True,httponly=True,samesite="strict")
        return r
    async def get(self,request:Request):
        alias=request.query_params.get("device","")
        if not ALIAS.fullmatch(alias):alias=""
        ticket=self.ticket()
        choices=""
        if self.managed is not None:
            actions=(("list","Показать устройства"),("new","Добавить новое устройство"),
                     ("pair","Получить код для известного имени"),
                     ("pause","Приостановить удалённый доступ"),
                     ("resume","Возобновить удалённый доступ"))
            selected=request.query_params.get("action","list")
            if selected not in dict(actions):selected="list"
            choices='<label for="action">Действие</label><select id="action" name="action">'+''.join(
                '<option value="'+a+'"'+(' selected' if a==selected else '')+'>'+html.escape(label)+'</option>'
                for a,label in actions)+'</select>'
        required='' if self.managed is not None else ' required'
        r=page("Устройства BLAZAR" if self.managed is not None else "Подключить устройство",
            '<p>Установи BLAZAR Android Agent и получи одноразовый код подключения.</p>'
            '<form method="post" action="'+PATH+'" autocomplete="off">'
            '<input type="hidden" name="ticket" value="'+html.escape(ticket)+'">'+choices+
            '<label for="alias">Имя устройства (например, android-home)</label>'
            '<input id="alias" name="alias"'+required+' maxlength="40" autocapitalize="none" spellcheck="false" value="'+html.escape(alias)+'">'
            '<label for="password">Пароль владельца BLAZAR</label>'
            '<input type="password" id="password" name="password" required maxlength="256" autocomplete="current-password">'
            '<button type="submit">'+("Подтвердить действие" if self.managed is not None else "Получить код подключения")+'</button></form>'
            '<small>Код действует 5 минут. Уже зарегистрированные устройства не заменяются.</small>'+
            ('<small>Для просмотра имя не нужно. Новое имя даёт доступ только к обычному Android Native; межустройственные маршруты требуют отдельного согласования. Перед паузой заверши активные передачи. Пауза не удаляет ключ и не останавливает локальные задачи.</small>' if self.managed is not None else ''),form=True)
        r.set_cookie(COOKIE,ticket,max_age=FORM_TTL,path=PATH,secure=True,httponly=True,samesite="strict")
        return r
    async def post(self,request:Request):
        if request.headers.getlist("origin")!=[self.provider.issuer] or request.headers.get("content-type","").split(";")[0]!="application/x-www-form-urlencoded":
            return self.error("Недопустимый источник запроса.",403)
        raw=await request.body()
        if len(raw)>4096:return self.error("Запрос слишком большой.",413)
        try:
            form=parse_qs(raw.decode("utf-8"),strict_parsing=True,keep_blank_values=True,max_num_fields=4 if self.managed is not None else 3,encoding="utf-8",errors="strict")
            base={"ticket","alias","password"}
            if (set(form)!=base and not (self.managed is not None and set(form)==base|{"action"})) or any(len(v)!=1 for v in form.values()):raise ValueError()
            ticket,alias,password=(form[k][0] for k in ("ticket","alias","password"))
            action=form.get("action",["pair"])[0]
            if action not in ("pair","list","new","pause","resume") or (self.managed is None and action!="pair"):
                raise ValueError()
            if (action!="list" or alias) and not ALIAS.fullmatch(alias):raise ValueError()
            if not 1<=len(password)<=256:raise ValueError()
        except (ValueError,UnicodeError):
            return self.error("Некорректная форма.",400)
        if not self.valid(ticket,request.cookies.get(COOKIE)):
            return self.error("Открой форму заново. Срок запроса истёк.",403)
        state=self.claim(ticket)
        if state=="rate":return self.error("Слишком много попыток. Повтори позже.",429)
        if state!="ok":return self.error("Запрос уже использован.",409)
        # Match the existing owner authentication; serialized by the gateway event loop.
        if not check_owner_password(password,self.provider.password_hash):
            self.failed_login()
            return self.error("Пароль владельца не подтверждён.",401)
        async with self.action_lock:
            return await self.owner_action(action,alias)

    def done(self,title,body):
        r=page(title,body+'<p><a href="'+PATH+'">К управлению устройствами</a></p>')
        r.delete_cookie(COOKIE,path=PATH,secure=True,httponly=True,samesite="strict")
        return r

    async def owner_action(self,action,alias):
        configured=self.policy.configured("owner")
        if action=="list":
            known=self.managed.known(configured)
            allowed=set(self.managed.effective(configured))
            try:
                snapshot=await anyio.to_thread.run_sync(self.backend._read)
            except (OSError,ValueError,RuntimeError,KeyError):
                snapshot=None
            lines=[]
            for name in known:
                row=snapshot.get(name) if snapshot is not None else None
                if snapshot is None:state="Статус недоступен"
                elif row is None:state="Не привязано"
                elif row.get("revoked"):state="Ключ отозван"
                elif row.get("last_seen") is None:state="Привязано, heartbeat ещё не получен"
                else:
                    age=max(0,int(time.time())-int(row["last_seen"]))
                    state=("Недавний heartbeat" if age<=2100 else "Heartbeat устарел")+" ("+str(age//60)+" мин назад)"
                lines.append('<p><strong>'+html.escape(name)+'</strong><br>'+html.escape(state)+
                             '<br>'+("Удалённый доступ разрешён" if name in allowed else "Удалённый доступ приостановлен")+'</p>')
            return self.done("Устройства",''.join(lines) or '<p>Устройства не добавлены.</p>')
        if action in ("pause","resume"):
            try:self.managed.set_enabled(configured,alias,action=="resume")
            except PermissionError:return self.error("Устройство неизвестно.",403)
            return self.done("Доступ изменён",
                '<p>'+html.escape(alias)+': '+("новые запросы разрешены; ключ должен оставаться действующим." if action=="resume" else
                "новые запросы через gateway запрещены. Уже принятые команды и локальные процессы не отменены.")+'</p>')
        if action=="new":
            try:self.managed.check_new(configured,alias)
            except PermissionError:return self.error("Выбери новое имя Android-устройства. Оно должно быть свободным.",409)
        elif alias not in self.policy.devices("owner"):
            return self.error("Идентификатор не разрешён в текущей конфигурации.",403)
        try:
            code=await anyio.to_thread.run_sync(self.client.issue_pairing,alias)
            if not isinstance(code,str) or not CODE.fullmatch(code):
                return self.error("Получен некорректный ответ сервера.",503)
            if action=="new":
                # Never adopt an existing registered key: the original registry
                # refuses pair_issue for every already registered alias.
                self.managed.approve_new(self.policy.configured("owner"),alias)
        except PermissionError:
            return self.error("Имя уже используется или выдача кода недоступна.",409)
        except (OSError,ValueError,RuntimeError,KeyError):
            return self.error("Выдача кода не подтверждена. Не повторяй неизвестное действие автоматически.",503)
        return self.done("Код готов",'<p>Устройство: <strong>'+html.escape(alias)+'</strong></p>'
            '<label for="code">Одноразовый код (выдели и скопируй)</label>'
            '<textarea id="code" rows="2" readonly spellcheck="false">'+html.escape(code)+'</textarea>'
            '<p>Открой BLAZAR Android Agent, вставь код и нажми «Pair device». Срок действия — 5 минут.</p>'
            '<small>Не отправляй код в чат или по почте. Он показывается только здесь.</small>')
    def app(self):
        return Starlette(routes=[Route(PATH,self.get,methods=["GET"]),Route(PATH,self.post,methods=["POST"])])

def create_enrollment_app(provider,policy,client,*,backend=None,managed=None):
    return Enrollment(provider,policy,client,backend=backend,managed=managed).app()
