"""SupremeAI Native Admin Authentication Module (Zero-Firebase).

Re-exports from gateway.service.admin_auth for backward compatibility with root gateway consumers.

বাংলা মন্তব্য (audit 2026-12-28 wildcard elimination): explicit name lists
replace the former `import *` re-exports. The lists are the canonical
module's public API (defined names/constants); transitive stdlib re-exports
(os, json, ...) that the wildcard leaked are intentionally dropped — nothing
in apps/tests/ops/scripts imports them through this shim (AST-verified).
"""

from __future__ import annotations

try:
    from gateway.service.admin_auth import (
        DEFAULT_ADMIN_UID,
        DEFAULT_JWT_EXPIRY_HOURS,
        DEFAULT_TRUSTED_BROWSER_DAYS,
        TRUSTED_BROWSER_COOKIE,
        AdminLoginRequest,
        AdminTotpVerifyRequest,
        TenantAdminLoginRequest,
        admin_login,
        admin_logout,
        admin_me,
        admin_totp_setup,
        admin_totp_verify,
        build_provisioning_uri,
        check_totp,
        generate_totp_secret,
        get_jwt_secret,
        get_vault_secret,
        get_vault_secret_async,
        is_admin_token,
        issue_admin_jwt,
        issue_trusted_browser_token,
        list_trusted_browsers,
        logger,
        platform_tenant_overview,
        primary_admin_email,
        revoke_all_trusted_browsers,
        revoke_trusted_browser,
        router,
        tenant_admin_dashboard,
        tenant_admin_login,
        verify_admin_jwt,
        verify_trusted_browser_token,
    )
except ImportError:
    from service.admin_auth import (  # noqa: F401
        DEFAULT_ADMIN_UID,
        DEFAULT_JWT_EXPIRY_HOURS,
        DEFAULT_TRUSTED_BROWSER_DAYS,
        TRUSTED_BROWSER_COOKIE,
        AdminLoginRequest,
        AdminTotpVerifyRequest,
        TenantAdminLoginRequest,
        admin_login,
        admin_logout,
        admin_me,
        admin_totp_setup,
        admin_totp_verify,
        build_provisioning_uri,
        check_totp,
        generate_totp_secret,
        get_jwt_secret,
        get_vault_secret,
        get_vault_secret_async,
        is_admin_token,
        issue_admin_jwt,
        issue_trusted_browser_token,
        list_trusted_browsers,
        logger,
        platform_tenant_overview,
        primary_admin_email,
        revoke_all_trusted_browsers,
        revoke_trusted_browser,
        router,
        tenant_admin_dashboard,
        tenant_admin_login,
        verify_admin_jwt,
        verify_trusted_browser_token,
    )
