# Deploying to one Oracle Cloud "Always Free" VM

When you're done:
```
https://mannchaha.com        → API: WhatsApp webhook, /pay/<token>, /q/<token>.pdf, /admin   (Caddy → app)
https://app.mannchaha.com    → contractor dashboard                                       (Caddy → dashboard)
```
Everything runs on one VM with `docker compose`: Postgres, the FastAPI app (migrations and the job
worker run inside it), the Next.js dashboard, and Caddy, which gets the HTTPS certificates automatically.
The files work on any Ubuntu VPS (DigitalOcean, Lightsail) if Oracle doesn't work out.

Files: `docker-compose.prod.yml`, `deploy/Caddyfile`, `deploy/backup.sh`, `.env.prod.example`,
`dashboard/Dockerfile`, `backend/Dockerfile`.

## Current deployment (log; keep this up to date)
| Step | State | Notes |
|---|---|---|
| 1. VM | ✅ 2026-12-03 | Oracle ARM VM, public IP `150.230.238.149`. SSH key on the laptop: `~/.ssh/oracle_vm.key` → `ssh -i ~/.ssh/oracle_vm.key ubuntu@150.230.238.149` |
| 2. Ports | ✅ | 80/443 open in the Security List and iptables |
| 3. DNS | ✅ | `mannchaha.com`, `app.mannchaha.com` → A record to the VM; `www` is a CNAME to the apex |
| 4–5. Server + code | ✅ | Repo at `~/voice-to-quote` (deploy key) |
| 6. Secrets | ✅ | `backend/.env` copied from the laptop; its `ADMIN_TOKEN` is the same as the laptop's |
| 7. Start | ✅ | All 4 containers up; `/health` ok; cert from Let's Encrypt (valid to 2027-03-03); `/privacy` live |
| 8. Webhook | ✅ inbound | Meta delivers messages to `/webhook` (checked 2026-12-03). **Outbound blocked by Meta**, see below |
| 9. First contractor | ✅ 2026-12-04 | Contractor id 1 "Enror" (owner's number), unregistered, state 27, 40% advance, demo rate card (11 items) |
| 10. Backups | ✅ 2026-12-04 | ubuntu crontab `0 21 * * *` UTC (02:30 IST) → `backups/`, 14 days. First nightly run 2026-12-03 21:00 UTC ok (DB dump valid). Files archive was empty because `backend/.env` set `DATA_DIR=./data` outside the volume; compose now forces `DATA_DIR=/data` |

**WhatsApp number:** +1 555-898-1806, display name "Mannchaha". A Meta-provided number in LIVE mode
(TIER_250), not the sandbox test number. Move to an Indian number before the pilot.

**Meta account status (2026-12-04): unblocked.** From `GET https://graph.facebook.com/<ver>/<WA_PHONE_NUMBER_ID>?fields=health_status,name_status`:
- [x] WABA payment method added; WABA `AVAILABLE`, `account_review_status` `APPROVED`.
- [x] Business verification passed (Udyam certificate, sole proprietorship "MANNCHAHA").
- [x] Display name "Mannchaha" `APPROVED`; number `AVAILABLE`.
- [x] Domain `mannchaha.com` verified (meta tag on `/`).
- [x] All 8 templates `APPROVED` (`login_otp` created after verification with `create_templates --only login_otp`).
- [x] Real outbound delivery confirmed 2026-12-04 15:30 UTC: replies to "Hi" and "Cancel" were `sent` and `read` on the owner's phone; leftover quote 1 is `cancelled`.
- [ ] Indian phone number before the pilot.

**Deploy log** (newest first):
| Date | Commit | What | How |
|---|---|---|---|
| 2026-12-04 | `f3f9809` | Meta domain-verification meta tag on the home page; `create_templates --only` | rebuilt `app`; mannchaha.com then **Verified** in Business Settings → Domains |
| 2026-12-04 | `8d79df5` | WhatsApp contractor signup (migration 0008 `signups`); prod DB wiped first (backup `db-20261204-1702.sql.gz`) | rebuilt `app`; health ok, alembic at 0008 |
| 2026-12-05 | `37cf6c0` | Rate-card Hinglish/Marathi aliases + learning (migration 0009 `rate_items.auto_aliases`, `rate_aliases` job) | rebuilt `app` + `dashboard`; alembic 0009; `scripts.backfill_aliases` filled contractor 2's 33 rows (Haiku, 6.6 s) |
| 2026-12-05 | `77c01b5` | Read-back per-piece sizes and unit conversions; fewer, complete questions (extraction prompt + matcher lists up to 4 choices) | rebuilt `app`; health ok |
| 2026-12-05 | `296d90a` | Pay page: QR scales instead of cropping; above ₹1 lakh no fixed UPI amount + pay-in-parts note | rebuilt `app`; health ok; live pay page checked |
| 2026-12-05 | `d924d2e` | Pay page leads with the QR (Download QR `/pay/{token}/qr.png`, Copy UPI ID); business UPI ID tip in signup + Settings | rebuilt `app` + `dashboard`; health ok; qr.png 200 |
| 2026-12-05 | `9d287ca` | Customer-sent payment proof → contractor taps → customer gets receipt + balance; migration 0010; templates `payment_proof` + `payment_received` submitted (PENDING) | rebuilt `app`; health ok; DB at 0010 |
| 2026-12-05 | `94c7504` | Customer saying "maine bhej diya" without proof → asked for a screenshot or SMS, nothing relayed | rebuilt `app`; health ok |
| 2026-12-05 | `de6115e` | Customer confirmation template switched to `payment_confirmed` (old `payment_received` came back MARKETING) | rebuilt `app`; health ok |
| 2026-12-05 | `16c0868` | Resent payment proof recognised (file hash, UTR + app transaction ID, same-amount warning); migration 0011 | rebuilt `app`; health ok; DB at 0011 |
| 2026-12-05 | `084952d` | Duplicate check repeated at the mark tap (customer proof and contractor buttons) | rebuilt `app`; health ok |
| 2026-12-05 | `551f34b` | Unregistered/composition part-payment receipts no longer split out GST; RV/26-27/0001 corrected in the DB (line 0.85 → 1.00, PDF re-rendered) | rebuilt `app`; health ok |
| 2026-12-05 | `43620af` | Register button: `/register` page (wa.me link + QR), site and dashboard-login links; `WA_DISPLAY_NUMBER=15558981806` added to the VM `backend/.env` | rebuilt `app` + `dashboard`; health ok; /register live |
| 2026-12-05 | `685c2d3` | Estimates without GST (EST series, no pay flow) + "Quotation banao" to a quotation with GST; dashboard labels/filter | rebuilt `app` + `dashboard`; health ok; no migration |
| 2026-12-04 | `f4809ff` | Part payments: payment rows, remaining amounts, one receipt per payment (migration `0007` ran on startup) | rebuilt `app`, `dashboard` |
| 2026-12-04 | `5d0f212` | UPI-only payments: forwarded bank SMS / UPI screenshot matched to dues, tap to mark paid | rebuilt `app` |
| 2026-12-04 | `7539aa9` | GST receipt vouchers for advances (migration `0006` ran on startup) | rebuilt `app`, `dashboard` |
| 2026-12-04 | `4f824b6` | Quote rejected / expired states (migration `0005` ran on startup) | rebuilt `app`, `dashboard` |
| 2026-12-04 | `cb2f76b` | "Hi" / small talk with no draft open gets a how-to hint, not a new draft | rebuilt `app` |
| 2026-12-04 | `68e93fd` | Favicon, app icons, web manifest on both sites | rebuilt `app` + `dashboard` |
| 2026-12-04 | `e6b4e6d` | Compose forces `DATA_DIR=/data` (uploads on the backed-up volume) | restarted `app` |
| 2026-12-04 | `2c2b917` | Redesign of the dashboard and public pages (`DESIGN.md`) | full `up -d --build` |
| 2026-12-03 | `bce43d2` | Public home page, privacy page, first deploy | steps 1–9 |

**Production state (2026-12-04, after `f4809ff`):**
- DB at Alembic migration `0007`: `0005` quote rejected/expired columns, `0006` `receipt_vouchers`, `0007` `payments` (vouchers now one per payment).
- The `payments` and `receipt_vouchers` tables are empty: no real payment has been recorded yet.
- Every 2026-12-04 deploy was checked: app healthy, no errors in the log, `/health` ok, dashboard `/login` 200.
- Payments are UPI-only by the owner's decision (no Razorpay), so there are no payment-gateway secrets or webhooks to configure.
- A routine deploy is `git pull` then `docker compose -f docker-compose.prod.yml up -d --build app` (plus `dashboard` when `dashboard/` changed). New migrations run when the app starts; check for `Running upgrade` in `docker compose -f docker-compose.prod.yml logs --since 5m app`.

Leftover from the first test: quote 1 (customer "Patil") is `awaiting_confirm`; send "cancel" when sending works.

---

## 1. Create the Oracle account and the VM
1. Sign up at <https://www.oracle.com/cloud/free/>.
   - **Home region: India West (Mumbai) or India South (Hyderabad).** You can't change it later, and the
     free VMs only run in the home region.
   - Use a Visa or Mastercard **credit** card (RuPay is refused). There's a small verification hold;
     Always Free resources are never charged.
2. Menu → Compute → Instances → **Create instance**:
   - **Image:** Canonical Ubuntu 24.04.
   - **Shape:** Ampere → `VM.Standard.A1.Flex`, **2 OCPU, 12 GB** (or whatever the free allowance in
     your account shows).
   - **Networking:** keep the default VCN and public subnet, and *assign a public IPv4 address*.
   - **SSH keys:** "Generate a key pair for me" → **download the private key** (you can't get it again).
   - **Boot volume:** 100 GB is fine (200 GB in total is free).
   - "Out of capacity" means no free ARM machines are left in the region right now. Try again later or in
     another availability domain. It usually works within a few tries.
3. Optional, recommended: Networking → IP management → **Reserved public IPs**. Reserve one and attach it
   to the VM, so the IP doesn't change if you ever re-create the VM (one is free).

## 2. Open ports 80 and 443 (two places; this is the usual Oracle gotcha)
1. **Oracle firewall:** Instance → subnet → **Security List** → Add ingress rules, source `0.0.0.0/0`:
   - TCP, destination port `80`
   - TCP, destination port `443`
   - UDP, destination port `443` (HTTP/3; optional)
2. **Ubuntu firewall** (Oracle images ship with iptables rules that reject everything except SSH). On the VM:
   ```bash
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p udp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```

## 3. DNS (at your domain registrar)
| Type | Name | Value |
|---|---|---|
| A | `@` (mannchaha.com) | the VM's public IP |
| A | `app` | the VM's public IP |
| A | `www` | the VM's public IP |

Check from your laptop: `nslookup mannchaha.com` and `nslookup app.mannchaha.com` should both return the
IP. **Do this before step 6.** Caddy needs DNS working to get certificates. If you use Cloudflare, set
these records to "DNS only" (grey cloud) at first.

## 4. Prepare the server
```bash
ssh -i <downloaded-key> ubuntu@<VM-IP>        # on Windows: icacls the key so only you can read it, or use PuTTY

sudo apt update && sudo apt -y upgrade
sudo apt -y install docker.io docker-compose-v2 git
sudo usermod -aG docker ubuntu                 # then log out and back in
docker compose version                         # should print v2.x
```

## 5. Get the code (private GitHub repo → read-only deploy key)
```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_deploy -N ""
cat ~/.ssh/github_deploy.pub
```
GitHub → repo → Settings → **Deploy keys** → Add key → paste it (leave "Allow write access" **off**). Then:
```bash
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/github_deploy
EOF
git clone git@github.com:piyushwarghane/voice-to-quote.git
cd voice-to-quote
```

## 6. Secrets (two files, never committed)
1. **Compose variables** (`./.env`):
   ```bash
   cp .env.prod.example .env
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # paste as POSTGRES_PASSWORD
   nano .env
   ```
2. **App settings** (`backend/.env`). Copy it from your laptop. Don't paste secrets into chats.
   ```bash
   # on your laptop, from the repo root:
   scp -i <downloaded-key> backend/.env ubuntu@<VM-IP>:~/voice-to-quote/backend/.env
   ```
   Check it has: `WA_ACCESS_TOKEN`, `WA_PHONE_NUMBER_ID`, `WA_APP_SECRET`, `WA_VERIFY_TOKEN`, `WA_WABA_ID`,
   `WA_APP_ID`, `ANTHROPIC_API_KEY`, `SARVAM_API_KEY`, `AUTH_SECRET`, `ADMIN_TOKEN`.
   - The compose file overrides `DATABASE_URL`, `PUBLIC_BASE_URL` (`https://$DOMAIN`), `DATA_DIR=/data`
     (the files volume) and `ENVIRONMENT=production`, so their values in `backend/.env` don't matter on the server.
   - Keep `STORAGE_BACKEND=local` for the pilot (files go to a Docker volume, covered by the backup).
     Move to R2 later.
   - `WA_APP_SECRET` matters: without it, webhook signatures aren't checked.

## 7. Start
```bash
docker compose -f docker-compose.prod.yml up -d --build    # the first build takes ~5–10 min on ARM
docker compose -f docker-compose.prod.yml ps               # all four "running"; app turns "healthy"
docker compose -f docker-compose.prod.yml logs -f app      # migrations, then "Uvicorn running"
docker compose -f docker-compose.prod.yml logs caddy | grep -i certificate
```
Checks (from your laptop):
```bash
curl https://mannchaha.com/health                                   # {"ok":true}
curl "https://mannchaha.com/webhook?hub.mode=subscribe&hub.verify_token=<WA_VERIFY_TOKEN>&hub.challenge=123"   # 123
```
Then open <https://app.mannchaha.com> and you should see the login page.

## 8. Connect the WhatsApp webhook
Meta developer app → WhatsApp → **Configuration** → Webhook:
- **Callback URL:** `https://mannchaha.com/webhook`
- **Verify token:** the `WA_VERIFY_TOKEN` from `backend/.env`
- Click *Verify and save*, then under Webhook fields **subscribe to `messages`**. This one field carries
  incoming messages, button taps and delivery statuses.

If messages from your phone never show up in `logs -f app`, check the app's mode (App Dashboard top
bar). Meta may require the app to be **Live** (which needs a privacy-policy URL) to deliver real
messages. On the test number, also add your phones as recipients on the API Setup page.

## 9. Add yourself as the first contractor
```bash
curl -X POST https://mannchaha.com/admin/contractors \
  -H "X-Admin-Token: <ADMIN_TOKEN>" -H "Content-Type: application/json" \
  -d '{"wa_phone":"91XXXXXXXXXX","business_name":"Mannchaha Interiors","owner_name":"...","state_code":"27","gst_scheme":"unregistered","upi_vpa":"you@upi","advance_percent":40}'

# optional: a starting rate card (CSV, same format as backend/samples/rate_card_demo.csv)
curl -X PUT https://mannchaha.com/admin/contractors/91XXXXXXXXXX/rate-card \
  -H "X-Admin-Token: <ADMIN_TOKEN>" -F file=@backend/samples/rate_card_demo.csv
```
Then send a voice note to the WhatsApp number. Pilot numbers: `GET /admin/metrics` with the same header.

## 10. Backups
```bash
chmod +x deploy/backup.sh && ./deploy/backup.sh     # test once
crontab -e
# add: nightly at 02:30 server time
30 2 * * * cd /home/ubuntu/voice-to-quote && ./deploy/backup.sh >> backups/backup.log 2>&1
```
Backups land in `~/voice-to-quote/backups/` (14 days). That's on the same VM, so now and then copy them off:
`scp -r -i <key> ubuntu@<VM-IP>:~/voice-to-quote/backups ./vq-backups` (automatic off-site copies to R2: later).

## 11. Updating
```bash
cd ~/voice-to-quote
git pull
docker compose -f docker-compose.prod.yml up -d --build    # migrations run on app start
docker image prune -f                                      # free old image layers
```
Only some services changed? Rebuild just those (`db` and `caddy` keep running):
```bash
docker compose -f docker-compose.prod.yml up -d --build app dashboard   # or just `app`; a compose-only change needs no --build
until docker compose -f docker-compose.prod.yml ps app | grep -q "(healthy)"; do sleep 3; done
```
Then check from the laptop: `curl https://mannchaha.com/health`, open both sites, and add a row to the deploy log above.
Jobs live in Postgres, so a restart loses nothing; scheduled reminders fire after it comes back.

## Troubleshooting
| Symptom | Likely cause |
|---|---|
| Browser can't connect at all | Port 80/443 closed: check **both** step 2 places |
| Caddy log: certificate / ACME errors | DNS not pointing at the VM yet, or port 80 closed. Caddy retries on its own |
| 502 from Caddy | `app` or `dashboard` still starting or crashed: `docker compose -f docker-compose.prod.yml logs app` |
| Meta "Verify and save" fails | Wrong `WA_VERIFY_TOKEN`, or https not working yet (`curl` check in step 7) |
| Webhook POSTs get 401/403 in the app log | `WA_APP_SECRET` doesn't match the Meta app |
| Login code never arrives | Outside the 24 h window, and `login_otp` isn't approved yet: message the bot first, then log in |
| Messages arrive (webhook 200, Claude runs) but no reply reaches the phone | Meta blocks sending. Look for `wa_status` jobs with `failed` / `WhatsApp send failed` in the app log, then check `health_status` (see "Current deployment") |
| `131031 Business Account locked` | WABA payment method missing or failing (error 141006) |
| `131037 ... display name approval` | The number's display name isn't approved yet (often waits on business verification) |
| Disk filling up | `docker system df`; `docker image prune -f`; old backups |
