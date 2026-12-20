"""
SupremeAI 2.0 — Admin Pydantic Models
বাংলা মন্তব্য: অ্যাডমিন অথেন্টিকেশন ও ম্যানেজমেন্ট রাউটগুলোর জন্য ইনপুট ভ্যালিডেশন স্কিমা
"""

from pydantic import BaseModel, Field

# বাংলা মন্তব্য (#1580): Firebase login/TOTP request model সরানো — সংশ্লিষ্ট endpoint আর নেই।


class AdminEasyLoginRequest(BaseModel):
    code: str = Field(..., description="Easy login authentication code")


class UserContext(BaseModel):
    user_id: str
    role: str = "viewer"
    roles: list[str] = Field(default_factory=list)
    expires_at: str | None = None
    scopes: tuple[str, ...] | None = None
