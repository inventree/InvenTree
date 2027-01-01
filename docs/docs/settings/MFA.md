---
title: InvenTree Multi-Factor Authentication
---

## Multi-Factor Authentication

Multi-factor authentication (MFA) asks for a second proof of identity after the password (or SSO login). This is a widely adopted security feature on enterprise web services, and we strongly encourage enabling it if your instance is exposed to the public internet.

### Authentication Methods

Users register methods in the *Multi-Factor Authentication* section of their [Security settings](./user.md#security-settings). The following methods are available:

| Method | Technical name | What the user needs |
| --- | --- | --- |
| Authenticator App | [TOTP](https://en.wikipedia.org/wiki/Time-based_One-Time_Password) | An app that generates six-digit codes that change every 30 seconds, on a phone or in a password manager |
| Security Key or Passkey | [WebAuthn](https://en.wikipedia.org/wiki/WebAuthn) | A hardware security key (such as a USB or NFC key), the device's fingerprint or face unlock, or a passkey stored in a password manager |
| Recovery Codes | - | A list of single-use backup codes, used when the other methods are unavailable |

#### Authenticator App

The authenticator app method uses the [TOTP open standard](https://datatracker.ietf.org/doc/html/rfc6238), so there are many ways to hold the key and generate codes - physical devices, password managers and mobile apps all work. We do not advertise any particular app, but recommend keeping the password and the code generator separate from each other.

To register, scan the QR code shown by InvenTree with the app (or enter the secret manually), then enter the code the app displays to confirm.

#### Security Key or Passkey

This method uses the WebAuthn web standard. When registering, the browser asks which authenticator to use - a hardware key, the device's built-in biometrics or screen lock, or a passkey manager. Security keys and passkeys are resistant to phishing, as they only work on the site they were registered for.

!!! info "Secure connection required"
    Browsers only allow WebAuthn on secure (HTTPS) connections, with the exception of `localhost`. A security key or passkey is bound to the hostname used when it was registered, so it will not work if InvenTree is later accessed via a different hostname.

#### Recovery Codes

Recovery codes are generated automatically when the first authenticator app or security key is registered, and each code can be used a single time in place of another method. Store them somewhere safe, separate from your authenticator app or security key.

The remaining unused codes can be viewed at any time from the Security settings. Selecting *Generate New Codes* creates a fresh set and **invalidates all previous codes** - do this if you have used most of your codes, or if they may have been exposed.

#### Available Methods

The methods offered to users are controlled by the `INVENTREE_MFA_SUPPORTED_TYPES` [configuration option](../start/config.md#authentication), which takes the technical names `totp` (authenticator app), `webauthn` (security key or passkey) and `recovery_codes`. All three are enabled by default.

### Configuration

To make MFA mandatory for all users:

1. Enable it in the [global settings](../settings/global.md).

### Email Verification

Setting up MFA requires a verified email address. Users created by an administrator start with an unverified address; completing the password reset from their welcome email verifies it, after which they can set up MFA on first login. While MFA is enforced, users without any method are asked to register an authenticator app when they log in; other methods can be added afterwards from the account settings.

If a user's email address is still unverified (for example, if their account has more than one address), the MFA setup page offers to resend the verification email. As a last resort, an admin can mark the address as verified in the [Database Admin interface](../settings/db_admin.md) (*Accounts* → *Email addresses*).

### Security Consideration

Password based [basic authentication](../api/index.md#basic-auth) against the API is refused for users with MFA configured, and for all users while MFA is enforced. API clients should use tokens (generated in the user interface) or [OAuth2](../api/oidc.md) instead.

While MFA is enforced:

- Users without MFA must set it up before they can use the web interface or API with their session.
- [API tokens](../api/token.md) cannot be requested until MFA is set up.
- Existing API tokens of users without MFA are refused. They are not deleted, and work again once the user sets up MFA.
- Existing OAuth2 credentials of users without MFA are refused, including refresh token exchanges. They are not revoked, and can work again once the user sets up MFA.

Enabling enforcement ends all existing user sessions immediately.

API and OAuth2 tokens are bearer credentials: a valid token is not challenged for a second factor on each request. Users with MFA configured can only request an API token shortly after logging in (including their second factor). Treat tokens like passwords and revoke any that may have been exposed, including OAuth2 refresh tokens. Administrators who enable enforcement on an existing instance should review the issued tokens in the [Admin Center](../settings/admin.md#admin-center).

OAuth2 password grants are refused for users with MFA configured, and for all users while MFA is enforced.

### Remove MFA for a User

A user can lock themselves out if they lose access to all of their registered methods - for example, the phone with their authenticator app and their recovery codes. A system administrator can remove all MFA methods for the user from the command line:

{{ invoke_tabs("remove-mfa --username <username>") }}

To select the user by email address instead, use the `--mail` option.

The user can then log in with their password, and register new methods.

!!! warning "Verify the User"
    Removing MFA leaves the account protected only by its password. Confirm the identity of the person making the request before running this command.

If command line access is not available, an admin can delete the methods from the [Database Admin interface](./db_admin.md) (*MFA* → *Authenticators*). This should be a last resort and only done by people knowledgeable about the interface, as changes there might circumvent InvenTree's business and security logic.
