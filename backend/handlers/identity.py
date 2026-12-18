"""Resolve an authenticated principal from gateway context or a pinned OIDC signing key."""

import os


def owner_of(event):
    # requestContext must come from a trusted gateway, never the HTTP body.
    auth = event.get("requestContext", {}).get("authorizer") or {}
    claims = auth.get("jwt", {}).get("claims", {})
    iam = auth.get("iam", {})
    if claims.get("sub") and claims.get("iss"):
        return f"jwt:{claims['iss']}#{claims['sub']}"
    if iam.get("userArn"):
        return "iam:" + iam["userArn"]

    issuer, audience, key = (os.getenv("FOG_OIDC_" + k) for k in ("ISSUER", "AUDIENCE", "PUBLIC_KEY"))
    if not (issuer and audience and key):
        return None
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    scheme, _, token = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    import jwt

    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except (jwt.PyJWTError, TypeError, ValueError):
        return None
    if claims["sub"]:
        return f"jwt:{issuer}#{claims['sub']}"
    return None
