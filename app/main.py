import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.middleware.sessions import SessionMiddleware

from app.db import make_engine, make_session_factory
from app.models import Attempt, Connection, Draft, Event
from app.provider import LinkedInProvider, MockProvider, ProviderExpired, ProviderRejected


def create_app(engine=None, provider=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    secret = os.environ["SESSION_SECRET"]
    cipher = Fernet(os.environ["TOKEN_ENCRYPTION_KEY"].encode())
    app.add_middleware(SessionMiddleware, secret_key=secret, https_only=os.getenv("COOKIE_SECURE", "true").lower() == "true", same_site="lax")
    app.mount("/static", StaticFiles(directory="app/static"), name="static")
    templates = Jinja2Templates(directory="app/templates")
    factory = make_session_factory(engine or make_engine())
    if provider is None:
        mode = os.getenv("LINKEDIN_PROVIDER", "mock")
        if mode not in ("mock", "linkedin"):
            raise ValueError("Invalid provider")
        provider = MockProvider() if mode == "mock" else LinkedInProvider(os.environ["LINKEDIN_CLIENT_ID"], os.environ["LINKEDIN_CLIENT_SECRET"], os.environ["LINKEDIN_REDIRECT_URI"])
    app.state.provider = provider
    app.state.session_factory = factory
    operator_can_approve = os.getenv("OPERATOR_CAN_APPROVE", "false").lower() == "true"

    def csrf(request):
        return request.session.setdefault("csrf", secrets.token_urlsafe(32))

    async def form(request):
        data = await request.form()
        supplied = str(data.get("csrf_token", ""))
        if not request.session.get("csrf") or not hmac.compare_digest(request.session["csrf"], supplied):
            raise HTTPException(403, "CSRF inválido")
        return data

    def role(request, *allowed):
        if request.session.get("role") not in allowed:
            raise HTTPException(403, "Acesso negado")

    def view(request, template, **kwargs):
        return templates.TemplateResponse(request=request, name=template, context={"csrf": csrf(request), **kwargs})

    def redirect(path="/"):
        return RedirectResponse(path, status_code=303)

    def draft_or_404(db, draft_id):
        draft = db.get(Draft, draft_id)
        if not draft:
            raise HTTPException(404, "Rascunho não encontrado")
        return draft

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/login")
    def login_page(request: Request):
        return view(request, "login.html")

    @app.post("/login")
    async def login(request: Request):
        data = await form(request)
        username, password = str(data.get("username", "")), str(data.get("password", ""))
        found = None
        for candidate in ("owner", "operator"):
            expected_user = os.environ.get(candidate.upper() + "_USERNAME", "")
            expected_password = os.environ.get(candidate.upper() + "_PASSWORD", "")
            if expected_user and expected_password and hmac.compare_digest(username, expected_user) and hmac.compare_digest(password, expected_password):
                found = candidate
        if not found:
            return view(request, "login.html", error="Credenciais inválidas")
        request.session.clear()
        request.session.update(role=found, csrf=secrets.token_urlsafe(32))
        return redirect()

    @app.post("/logout")
    async def logout(request: Request):
        await form(request)
        request.session.clear()
        return redirect("/login")

    @app.get("/")
    def dashboard(request: Request):
        role(request, "owner", "operator")
        with factory() as db:
            drafts = db.scalars(select(Draft).order_by(Draft.id.desc())).all()
            connection = db.get(Connection, 1)
            return view(request, "dashboard.html", drafts=drafts, connection=connection)

    @app.post("/drafts")
    async def create_draft(request: Request):
        role(request, "operator")
        data = await form(request)
        text = str(data.get("text", "")).strip()
        if not text or len(text) > 3000:
            raise HTTPException(400, "Texto deve ter entre 1 e 3000 caracteres")
        with factory.begin() as db:
            draft = Draft(text=text, version=1, status="DRAFT")
            db.add(draft)
            db.flush()
            db.add(Event(draft_id=draft.id, action="Rascunho criado"))
            draft_id = draft.id
        return redirect(f"/drafts/{draft_id}")

    @app.get("/drafts/{draft_id}")
    def preview(request: Request, draft_id: int):
        role(request, "owner", "operator")
        with factory() as db:
            draft = draft_or_404(db, draft_id)
            events = db.scalars(select(Event).where(Event.draft_id == draft_id).order_by(Event.id.desc())).all()
            return view(request, "draft.html", draft=draft, events=events, idempotency_key=secrets.token_urlsafe(32), operator_can_approve=operator_can_approve)

    @app.post("/drafts/{draft_id}/edit")
    async def edit(request: Request, draft_id: int):
        role(request, "operator")
        data = await form(request)
        text = str(data.get("text", "")).strip()
        if not text or len(text) > 3000:
            raise HTTPException(400, "Texto inválido")
        with factory.begin() as db:
            draft = db.scalar(select(Draft).where(Draft.id == draft_id).with_for_update())
            if not draft:
                raise HTTPException(404)
            if draft.status not in ("DRAFT", "APPROVED", "FAILED"):
                raise HTTPException(409, "Rascunho não pode ser editado")
            draft.text, draft.version, draft.status = text, draft.version + 1, "DRAFT"
            draft.approved_text = draft.approved_version = draft.approved_subject = None
            db.add(Event(draft_id=draft_id, action="Editado; aprovação invalidada"))
        return redirect(f"/drafts/{draft_id}")

    @app.post("/drafts/{draft_id}/approve")
    async def approve(request: Request, draft_id: int):
        role(request, "owner", "operator")
        is_operator = request.session["role"] == "operator"
        if is_operator and not operator_can_approve:
            raise HTTPException(403, "Acesso negado")
        data = await form(request)
        if is_operator and data.get("external_confirmation") != "yes":
            raise HTTPException(400, "Confirme a aprovação externa")
        with factory.begin() as db:
            draft = db.scalar(select(Draft).where(Draft.id == draft_id).with_for_update())
            connection = db.get(Connection, 1)
            if not draft:
                raise HTTPException(404)
            if not connection or draft.status != "DRAFT":
                raise HTTPException(409, "Conecte o LinkedIn e selecione um rascunho")
            if is_operator and str(data.get("version", "")) != str(draft.version):
                raise HTTPException(409, "A versão do rascunho mudou; confira a prévia")
            draft.status, draft.approved_text, draft.approved_version, draft.approved_subject = "APPROVED", draft.text, draft.version, connection.subject
            action = f"Aprovação externa registrada pelo operador para a versão {draft.version}; não verificada pela API" if is_operator else "Conteúdo aprovado pelo owner"
            db.add(Event(draft_id=draft_id, action=action))
        return redirect(f"/drafts/{draft_id}")

    @app.get("/auth/linkedin")
    async def connect(request: Request):
        role(request, "owner")
        state = secrets.token_urlsafe(32)
        request.session["oauth_state"] = state
        return RedirectResponse(await provider.authorization_url(state), status_code=303)

    @app.get("/auth/linkedin/callback")
    async def callback(request: Request, code: str = "", state: str = ""):
        role(request, "owner")
        expected = request.session.pop("oauth_state", "")
        if not expected or not hmac.compare_digest(expected, state) or not code:
            raise HTTPException(400, "State inválido ou autorização recusada")
        try:
            identity = await provider.exchange_code(code)
        except Exception:
            raise HTTPException(502, "Não foi possível conectar ao LinkedIn") from None
        with factory.begin() as db:
            connection = db.get(Connection, 1)
            if connection is None:
                connection = Connection(id=1)
                db.add(connection)
            connection.subject, connection.name = identity["sub"], identity["name"]
            connection.encrypted_token = cipher.encrypt(identity["access_token"].encode()).decode()
            connection.expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(identity["expires_in"]))
        return redirect()

    @app.post("/drafts/{draft_id}/publish")
    async def publish(request: Request, draft_id: int):
        role(request, "operator")
        data = await form(request)
        key = str(data.get("idempotency_key", ""))
        if not key or len(key) > 128:
            raise HTTPException(400, "Chave inválida")
        try:
            with factory.begin() as db:
                existing = db.get(Attempt, key)
                if existing:
                    if existing.draft_id != draft_id:
                        raise HTTPException(409, "Chave já utilizada")
                    return redirect(f"/drafts/{draft_id}")
                draft = db.scalar(select(Draft).where(Draft.id == draft_id).with_for_update())
                existing = db.get(Attempt, key)
                if existing:
                    if existing.draft_id != draft_id:
                        raise HTTPException(409, "Chave já utilizada")
                    return redirect(f"/drafts/{draft_id}")
                connection = db.get(Connection, 1)
                if not draft:
                    raise HTTPException(404)
                if not connection or draft.status != "APPROVED" or draft.approved_version != draft.version or draft.approved_text != draft.text or draft.approved_subject != connection.subject:
                    raise HTTPException(409, "Publicação não autorizada")
                expires = connection.expires_at
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
                if expires <= datetime.now(timezone.utc):
                    raise HTTPException(409, "Token expirado; reconecte o LinkedIn")
                token = cipher.decrypt(connection.encrypted_token.encode()).decode()
                subject, text = connection.subject, draft.approved_text
                draft.status = "PUBLISHING"
                db.add(Attempt(key=key, draft_id=draft_id, status="PUBLISHING"))
                db.add(Event(draft_id=draft_id, action="Publicação iniciada"))
        except IntegrityError:
            with factory() as db:
                existing = db.get(Attempt, key)
                if existing and existing.draft_id == draft_id:
                    return redirect(f"/drafts/{draft_id}")
            raise HTTPException(409, "Chave já utilizada") from None
        try:
            external_id = await provider.publish(token, subject, text)
            result, event = "PUBLISHED", "Publicação confirmada"
        except (ProviderExpired, ProviderRejected):
            result, event, external_id = "FAILED", "Publicação recusada; verifique a conexão", None
        except Exception:
            result, event, external_id = "UNKNOWN", "Resultado desconhecido; verificação manual necessária", None
        with factory.begin() as db:
            draft = db.scalar(select(Draft).where(Draft.id == draft_id).with_for_update())
            attempt = db.get(Attempt, key)
            if draft.status == "PUBLISHING":
                draft.status, draft.external_id, attempt.status = result, external_id, result
                db.add(Event(draft_id=draft_id, action=event))
        return redirect(f"/drafts/{draft_id}")

    @app.post("/drafts/{draft_id}/resolve")
    async def resolve(request: Request, draft_id: int):
        role(request, "owner")
        data = await form(request)
        resolution = str(data.get("resolution", ""))
        if resolution not in ("published", "not_published"):
            raise HTTPException(400)
        with factory.begin() as db:
            draft = db.scalar(select(Draft).where(Draft.id == draft_id).with_for_update())
            if not draft:
                raise HTTPException(404)
            if draft.status != "UNKNOWN":
                raise HTTPException(409)
            draft.status = "PUBLISHED" if resolution == "published" else "APPROVED"
            db.add(Event(draft_id=draft_id, action="Verificação manual: " + ("publicado" if resolution == "published" else "não publicado; nova tentativa autorizada")))
        return redirect(f"/drafts/{draft_id}")

    return app


app = create_app()
