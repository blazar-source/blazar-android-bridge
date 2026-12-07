# Standalone installation and usage

[Русская инструкция](INSTALL.ru.md) · [README](../README.md)

## 1. Requirements

- A clean Ubuntu 24.04 or comparable Linux system with systemd, Python 3.12, an administrator account, and a public lowercase DNS hostname with valid HTTPS. The installer targets a fresh installation; it refuses existing state and occupied internal ports.
- A DNS A/AAAA record pointing to your server. Configure your firewall to permit public TCP 80/443 for TLS and your own administrative access. Do **not** expose TCP 18768, 18769 or 18770, a Unix command socket, ADB, or the database.
- An Android 13+ device (SDK 33+). A build host with Python 3.12, JDK 17+, Android SDK platform 36 and Build Tools 36.0.0. Termux and Shizuku are optional.
- A remote MCP client supporting HTTPS, OAuth and streamable HTTP.

Use your real origin everywhere, for example `https://android.example.com` (replace the example with your own hostname). No path, custom port, uppercase hostname, trailing slash or credentials. The origin binds device signatures and OAuth issuer/resource.

## 2. Install the Linux services

On a clean VPS with the source checkout:

```bash
sudo apt update
sudo apt install python3 python3-venv curl iproute2 git caddy
git clone https://github.com/blazar-source/blazar-android-bridge.git
cd blazar-android-bridge
sudo bash deploy/install.sh https://android.example.com
```

Read the preflight; type INSTALL to approve. The script creates separate agent/gateway accounts, private state, a dedicated venv and loopback systemd services. Enter a strong unique owner password (20–256 characters) when prompted; it is stored as a scrypt verifier. Do not copy it into chat or logs. If installation fails, inspect the reported issue and preserve state; do not rerun over an existing installation.

The script writes a domain-specific Caddy template to `/etc/blazar-android-native/Caddyfile.example` and does not change your proxy or firewall. Review the template. On a **fresh Caddy installation only**, use it as the Caddyfile; merge the site block if an existing configuration is present instead of overwriting it:

```bash
sudo caddy validate --config /etc/blazar-android-native/Caddyfile.example --adapter caddyfile
# On a fresh host only, after reviewing the template:
sudo cp /etc/blazar-android-native/Caddyfile.example /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
```

Caddy obtains a certificate for your domain when DNS and inbound connectivity are correct. Verify HTTPS without disabling certificate validation:

```bash
curl -fsS https://android.example.com/.well-known/oauth-authorization-server
curl -fsS https://android.example.com/.well-known/oauth-protected-resource/mcp
curl -sS -o /dev/null -w '%{http_code}\n' https://android.example.com/mcp
```

The unauthenticated MCP request must return 401. Check that the metadata contains your exact issuer and MCP resource. The owner page is `https://android.example.com/owner/devices`. Never publish the password or pairing code. The source preview installer and TLS deployment are not yet independently accepted on a fresh public VPS.

## 3. Build your Android APK

On a build host, install Android SDK platform 36 and Build Tools 36.0.0 using the official Android SDK Manager or sdkmanager. Set ANDROID_HOME to your SDK directory and ensure Java/Javac/keytool and Python are on PATH.

Run the explicit dependency fetch; each artifact is SHA-256 pinned. The build refuses missing or mismatched dependencies. Alternatively place matching official artifacts in `agent/build/shizuku-sdk/`.

Linux/macOS (Bash):

```bash
export ANDROID_HOME="$HOME/Android/Sdk"  # change to your installed SDK
export BLAZAR_ANDROID_ORIGIN="https://android.example.com"
mkdir -p "$HOME/.blazar-signing"
keytool -genkeypair -storetype PKCS12 -keystore "$HOME/.blazar-signing/android-agent.p12" \
  -alias blazar-android -keyalg RSA -keysize 3072 -validity 3650 -dname "CN=My Android Agent"
export BLAZAR_KEYSTORE="$HOME/.blazar-signing/android-agent.p12"
export BLAZAR_KEY_ALIAS="blazar-android"
read -rs -p "Signing store password: " BLAZAR_STORE_PASS; echo
export BLAZAR_STORE_PASS
python3 agent/fetch_deps.py
python3 agent/build.py
unset BLAZAR_STORE_PASS BLAZAR_KEY_PASS
```

Windows (PowerShell):

```powershell
$env:ANDROID_HOME = "C:\AndroidSDK" # use your installed SDK
$env:BLAZAR_ANDROID_ORIGIN = "https://android.example.com"
$signing = Join-Path $HOME ".blazar-signing"
New-Item -ItemType Directory -Force $signing | Out-Null
$env:BLAZAR_KEYSTORE = Join-Path $signing "android-agent.p12"
$env:BLAZAR_KEY_ALIAS = "blazar-android"
keytool -genkeypair -storetype PKCS12 -keystore $env:BLAZAR_KEYSTORE -alias blazar-android -keyalg RSA -keysize 3072 -validity 3650 -dname "CN=My Android Agent"
$secret = Read-Host "Signing store password" -AsSecureString
$env:BLAZAR_STORE_PASS = [System.Net.NetworkCredential]::new("", $secret).Password
python agent/fetch_deps.py
python agent/build.py
Remove-Item Env:BLAZAR_STORE_PASS -ErrorAction SilentlyContinue
```

Generate your key only once; keep it private and backed up. For later builds reuse the same keystore and alias. The commands use a separate local signing identity, not the author's key. If a distinct key password is required, set BLAZAR_KEY_PASS for the build and unset it afterwards. Do not put passwords in shell history or Git. The output is `agent/build/blazar-agent.apk`; the build verifies its signature. Your exact HTTPS origin is embedded at build time (not editable on the phone in this preview). Rebuild for a different server; do not silently migrate a paired installation.

Install the APK through Android's normal package installer. Existing installations with a different signature cannot be updated in place. Do not bypass Android protections or uninstall a working Agent without a recovery plan.

## 4. Enroll and connect

1. Open the Agent. Choose Get pairing code or the owner page link.
2. In your browser, visit your server's `/owner/devices`, choose Add new device, enter a free lowercase alias and authenticate with your owner password. A one-time code is issued for five minutes.
3. Paste the code into the Agent, choose Pair device. If a pairing response is lost, use Recover pairing with the same code within its validity window. Never disclose it to an MCP client.
4. Allow the foreground notification, start Agent, and explicitly enable remote commands. Opt in to resume after restart if desired. Screen interaction, file access, Termux, APK installation, and Shizuku need separate owner permissions. Shizuku is not required for normal access.
5. Connect a compatible remote MCP client using `https://android.example.com/mcp`; authorize through the owner's OAuth approval page in your own browser. Start with `android_devices`, `android_status` and `android_device_info`.

Client configuration differs by application and may require a plan or developer setting that supports remote MCP. Do not enter credentials into an AI conversation.

### 4.1. Connect Android Bridge to ChatGPT directly (recommended)

The standalone installer above exposes an OAuth-protected HTTPS MCP endpoint. An OpenAI API key or Secure MCP Tunnel is **not required** for this connection.

1. Open [ChatGPT Plugins](https://chatgpt.com/#settings/Connectors) in the web app. Select **+ → Add custom MCP server**. Account/workspace permissions must allow custom MCP servers. The current interface does not require enabling developer mode first; older interfaces may differ.
2. Enter the name `BLAZAR Android Native` and an optional description (for example, "Manage my authorized Android devices").
3. Under Connection, select the server URL option and enter `https://android.example.com/mcp`, replacing the example with your actual domain.
4. Choose **OAuth**. The Bridge provides authorization metadata and Dynamic Client Registration (DCR). Use discovery/DCR if offered; do not enter an OpenAI API key, device pairing code or the owner password into the MCP URL or client-secret field. Do not choose unauthenticated access.
5. Review the risk warning, acknowledge it and select **Create as a plugin**. Install/connect the resulting personal plugin, if prompted. During OAuth, verify the browser opens your own HTTPS domain and enter the Bridge owner password only on its approval page. Approve access deliberately.
6. Review the discovered tools. In a chat, select the plugin with `@`, then ask it to call `android_devices` and `android_device_info` for your enrolled alias. A real device response is the acceptance criterion, not merely a successful plugin creation. Review write-action confirmations before approving them.

If discovery fails, verify HTTPS, both metadata endpoints from section 2, the exact MCP URL and OAuth settings. Keep the agent and server running. Do not weaken authentication to solve a connection error.

Official current UI reference: [Add custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server) · [ChatGPT Help Center](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).

### 4.2. Optional: OpenAI Secure MCP Tunnel

A tunnel provides a private connection from your MCP endpoint to supported OpenAI products. It is an alternative to direct MCP ingress, not a prerequisite for Android Bridge. The public standalone edition has not yet been accepted end-to-end through this optional transport. Follow OpenAI's current [Secure MCP Tunnel guide](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) and [tunnel-client onboarding](https://github.com/openai/tunnel-client/blob/master/docs/onboarding.md) for your version.

**Create the tunnel and a restricted runtime key**

1. Sign in to [OpenAI Platform](https://platform.openai.com/). Select your intended organization and make sure you have Tunnels Read + Manage permissions.
2. Open [Tunnels settings](https://platform.openai.com/settings/organization/tunnels). Create a tunnel, associate it with the intended ChatGPT workspace, and copy the full `tunnel_id`. If needed, use the [organization roles](https://platform.openai.com/settings/organization/people/roles) and [groups](https://platform.openai.com/settings/organization/people/groups) pages to arrange access with your administrator.
3. Open [Runtime API keys](https://platform.openai.com/settings/organization/api-keys). Create a separate restricted runtime key with Tunnels Read + Use for the intended tunnel. The runtime key authenticates tunnel-client to OpenAI, not ChatGPT to the Android Bridge. Never use an organization admin key as the daemon key. Copy the secret once and keep it in a private local secret store.
4. Download the supported [tunnel-client release](https://github.com/openai/tunnel-client/releases/latest) using the Platform download link or the official repository. Install the binary for the operating system/CPU on a host that can reach your MCP server and make outbound HTTPS connections to OpenAI. Check `tunnel-client help quickstart`.

**Run and verify the HTTP connection**

The official tunnel client supports an HTTP MCP binding through environment configuration. For a foreground test on Linux/Bash, use your existing HTTPS MCP endpoint as the upstream, so TLS and the canonical OAuth resource stay consistent. Replace the example tunnel ID and origin. Consult the current CLI help if your client version requires a different configuration workflow.

```bash
read -rs -p "Tunnel runtime API key: " CONTROL_PLANE_API_KEY; echo
export CONTROL_PLANE_API_KEY
export CONTROL_PLANE_TUNNEL_ID="tunnel_REPLACE_WITH_YOUR_ID"
export MCP_SERVER_URL="https://android.example.com/mcp"
tunnel-client run
```

The foreground process must remain running for discovery and tool calls. Inspect the client's local readiness UI/endpoints as described in the official onboarding guide; do not expose the admin UI publicly. Keep runtime secrets out of shell history, chat, logs, repository files and command-line arguments. After the test stops, unset the runtime key in that shell. For persistent operation use the official runtime/service deployment guidance with a protected secret source.

**Add the custom plugin**

Repeat section 4.1, but select **Tunnel** under Connection. Select the associated tunnel or enter the full `tunnel_id`; keep OAuth authentication enabled. The runtime API key is not entered in ChatGPT. Install/connect the plugin, authenticate on your own owner page, and test the same read-only tools. If the tunnel is not listed, verify the workspace association and Tunnels Read + Use permission.

Important: OpenAI's tunnel carries MCP traffic; it does not automatically publish the Android Agent HTTPS routes, owner web pages, or browser-facing OAuth endpoints. The Agent still needs its configured HTTPS origin. Any private-ingress deployment must preserve required device/OAuth reachability and exact origin/signature/resource binding; do not replace the origin with a tunnel ID or remove OAuth. Public plugin-directory submission is a separate OpenAI process; a private Secure MCP Tunnel is not a public plugin distribution endpoint.

This section is optional setup guidance based on official OpenAI documentation reviewed 2026-12-07, not a claim that the standalone tunnel path has been physically accepted.

## 5. Operations and recovery

- The owner page lists authorized devices and supports pause/resume of new gateway requests. A pause is not revocation, and does not necessarily stop already accepted commands or local jobs. Complete active work before pausing. To stop the Agent itself use its local Stop action; manage registered services separately.
- To revoke a lost device key, use the authorized Linux administrator procedure. Confirm the exact alias and understand that revocation is irreversible for that enrollment:

```bash
sudo runuser -u blazar-android-native-agent -- env BLAZAR_ANDROID_ORIGIN=https://android.example.com \
  /opt/blazar-android-native/venv/bin/python /opt/blazar-android-native/agent_pairing.py \
  --db /var/lib/blazar-android-native-agent/devices.sqlite3 revoke your-device
```

  Enroll a replacement with a new alias. Do not reassign the old key or reset the database.
- For connectivity, check DNS, TLS, the owner's internet/VPN if needed, notification and background settings. On the Agent use its signed heartbeat check. A successful heartbeat does not guarantee delivery of every command. Never repeat an operation with unknown outcome without checking its receipt.
- For diagnostics, use read-only service status and the local journal. Do not send secrets, device data or full logs to public issues.

```bash
sudo systemctl status blazar-native-pairing.service blazar-native-commands.service blazar-native-mcp.service blazar-native-status.timer
sudo journalctl -u blazar-native-mcp.service -n 100 --no-pager
```

- Back up state privately and consistently, along with your signing keystore and configuration. Do not restore an old database over new command receipts. For an update, use a compatible APK signed by your key with a higher versionCode. Ordinary upgrades should preserve pairing and preferences; Android may reject downgrades.
- This edition does not include the cross-host desktop peer_transfer coordinator. Optional Termux operations remain bounded by owner and Android permissions.

## 6. Source checks

With the pinned server dependencies installed in an isolated Python environment:

```bash
export BLAZAR_ANDROID_ORIGIN=https://android.example.test
python -B test_agent_pairing.py
python -B test_native_commands.py
python -B test_command_service_linux.py
python -B test_owner_device_management.py
python -B test_android_owner_oauth.py --native --commands --control
python -B agent/test_setup_status.py
```

The last fixture uses a JDK. These tests use disposable keys and databases, not live devices. Public fresh-host installation and physical onboarding are separate acceptance tasks.
