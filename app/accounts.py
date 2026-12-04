import smtplib
from datetime import timedelta
from email.message import EmailMessage

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from . import security
from .config import settings
from .errors import AppError
from .models import Grant, PasswordReset, User, WebSession, now

SESSION_DAYS = 30


def normalize(email: str) -> str:
    try:
        return validate_email(email.strip(), check_deliverability=False, test_environment=True).normalized.lower()
    except EmailNotValidError:
        raise AppError("Digite um e-mail válido.")


def check_strength(password: str):
    if not 10 <= len(password) <= 200:
        raise AppError("A senha deve ter de 10 a 200 caracteres.")


def open_session(db, user: User) -> str:
    token = security.new_token()
    db.add(WebSession(token_hash=security.digest(token), user_id=user.id, expires_at=now() + timedelta(days=SESSION_DAYS)))
    db.commit()
    return token


def register(db, email: str, password: str) -> User:
    email = normalize(email)
    check_strength(password)
    user = User(email=email, password_hash=security.hash_password(password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError("Já existe uma conta com este e-mail. Faça login ou recupere a senha.", 409)
    return user


def login(db, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not security.check_password(user.password_hash if user else None, password):
        raise AppError("E-mail ou senha incorretos.", 401)
    return user


def auto_user(db) -> User:
    """Conta usada enquanto o login está desligado."""
    email = settings.auto_login_email.lower()
    query = select(User).where(User.email == email)
    user = db.scalar(query)
    if not user:
        try:
            user = register(db, email, settings.auto_login_password)
        except AppError as e:
            if e.status != 409:
                raise
            user = db.scalar(query)  # outra requisição criou a conta agora
    return user


def session_user(db, token: str) -> User | None:
    return db.scalar(select(User).join(WebSession, WebSession.user_id == User.id)
                     .where(WebSession.token_hash == security.digest(token), WebSession.expires_at > now()))


def revoke_access(db, user: User):
    """Encerra as sessões web e os clientes MCP da conta."""
    db.execute(delete(WebSession).where(WebSession.user_id == user.id))
    db.execute(delete(Grant).where(Grant.user_id == user.id))


def start_reset(db, email: str) -> tuple[str, str] | None:
    """Retorna (e-mail, link). A resposta ao visitante é igual se a conta não existir."""
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not user:
        return None
    token = security.new_token()
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    db.add(PasswordReset(token_hash=security.digest(token), user_id=user.id, expires_at=now() + timedelta(hours=1)))
    db.commit()
    return user.email, f"{settings.front_url}/nova-senha#{token}"


def send_reset(to: str, link: str):
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = "Orçaí: nova senha", settings.mail_from, to
    msg.set_content(f"Para criar uma nova senha, abra este link em até 1 hora:\n\n{link}\n\n"
                    "Se você não pediu isso, ignore este e-mail.")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


def finish_reset(db, token: str, password: str):
    check_strength(password)
    reset = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == security.digest(token),
                                                  PasswordReset.expires_at > now()).with_for_update())
    if not reset:
        raise AppError("O link é inválido ou venceu. Peça outro.")
    user = db.get(User, reset.user_id)
    user.password_hash = security.hash_password(password)
    user.email_verified = True
    revoke_access(db, user)
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    db.commit()


def google_user(db, sub: str, email: str) -> User:
    """Só chame com um e-mail que o Google verificou."""
    email = email.lower()
    user = db.scalar(select(User).where(User.google_sub == sub))
    if user:
        return user
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email)
        db.add(user)
    elif not user.email_verified:
        # Outra pessoa pode ter criado a conta com este e-mail. O acesso antigo deixa de valer.
        user.password_hash = None
        revoke_access(db, user)
    user.google_sub, user.email_verified = sub, True
    db.commit()
    return user
