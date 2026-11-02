# Oracle Cloud Always Free Setup Guide — Deal Hunter Bot

> 3 October 2026 correction: use [the current 24/7 runbook](../docs/RUN_24_7.md).
> This older guide does not prove production readiness or guarantee a zero-cost
> allocation. Never generate replacement encryption keys for an existing DB.

This guide details how to set up the Deal Hunter Bot on an Oracle Cloud Infrastructure (OCI) Always Free Linux ARM64 instance with Caddy automatic HTTPS.

---

## 1. Oracle Cloud VM Provisioning

### 1.1 Compute Instance Specs (Always Free)
- **Shape:** `VM.Standard.A1.Flex` (ARM64 Ampere)
- **OCPUs:** 2 OCPUs
- **Memory:** 12 GB RAM
- **Operating System:** Ubuntu 24.04 LTS (aarch64 / ARM64)
- **Boot Disk:** 50 GB (within the 200 GB Always Free limit)
- **Cost:** ₹0.00 / month (100% Always Free)

> **Important:** Verify that the "Always Free Eligible" badge appears next to the shape, OS, and boot volume size during instance creation. Do not select paid options or other regions.

### 1.2 Virtual Cloud Network (VCN) Ingress Rules
Navigate to **Networking > Virtual Cloud Networks > Default Security List for [VCN] > Add Ingress Rules**:

| Source CIDR | IP Protocol | Destination Port Range | Description |
|---|---|---|---|
| `0.0.0.0/0` | TCP | `80` | HTTP (Caddy ACME challenge & HTTPS redirect) |
| `0.0.0.0/0` | TCP | `443` | HTTPS (Public Caddy TLS) |
| `YOUR_IP/32` | TCP | `22` | SSH Administration (restricted to your IP) |

> **Note:** Never open port `8000` (application dashboard) or SQLite ports to `0.0.0.0/0`. Port 8000 is loopback-only (`127.0.0.1:8000`).

---

## 2. Server Configuration

Connect to your instance:
```bash
ssh -i /path/to/your/ssh_key ubuntu@<YOUR_VM_PUBLIC_IP>
```

### 2.1 Host Firewall (iptables / ufw)
Oracle Ubuntu images include local iptables rules. Open ports 80 and 443 on the OS firewall:
```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

### 2.2 Install Docker & Docker Compose
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y ca-certificates curl gnupg

# Add Docker's official GPG key
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

# Add repository
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# Enable Docker service
sudo systemctl enable --now docker
sudo usermod -aG docker ubuntu
```

### 2.3 Create Protected Directories & Non-Root User
```bash
# Create dealhunter system user matching container UID 10001
sudo groupadd -g 10001 dealhunter || true
sudo useradd -u 10001 -g dealhunter -d /home/dealhunter -m -s /bin/bash dealhunter || true

# App persistent data directory
sudo mkdir -p /var/lib/deal-hunter
sudo chown -R 10001:10001 /var/lib/deal-hunter
sudo chmod 750 /var/lib/deal-hunter

# Master secrets directory (read-only to container)
sudo mkdir -p /etc/deal-hunter
sudo chown -R root:10001 /etc/deal-hunter
sudo chmod 750 /etc/deal-hunter
```

---

## 3. DuckDNS Hostname Configuration

1. Log in to [DuckDNS](https://www.duckdns.org) with your GitHub, Reddit, or Google account.
2. Create a subdomain (e.g. `dealhunter.duckdns.org`) pointing to your VM's public IP.
3. Set up automated DDNS updates via cron on the VM:
```bash
mkdir -p ~/duckdns
cat << 'EOF' > ~/duckdns/duck.sh
echo url="https://www.duckdns.org/update?domains=YOUR_SUBDOMAIN&token=YOUR_DUCKDNS_TOKEN&ip=" | curl -k -o ~/duckdns/duck.log -K -
EOF
chmod 700 ~/duckdns/duck.sh

# Add to crontab (runs every 10 minutes)
(crontab -l 2>/dev/null; echo "*/10 * * * * ~/duckdns/duck.sh >/dev/null 2>&1") | crontab -
```

---

## 4. Deploying the Application

### 4.1 Clone Repository & Setup Secrets
```bash
sudo git clone -b codex/production-readiness https://github.com/RohitBhakta07/Telegram_BOt_2.git /opt/deal-hunter-bot
cd /opt/deal-hunter-bot

# Copy production env template
sudo cp deploy/production.env.example /etc/deal-hunter/production.env

# Generate secure random master keys
MASTER_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")
FLASK_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")
BACKUP_KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")

sudo sed -i "s/replace_with_at_least_32_random_characters_master_key/$MASTER_KEY/" /etc/deal-hunter/production.env
sudo sed -i "s/replace_with_stable_random_secret_key_for_flask_sessions/$FLASK_KEY/" /etc/deal-hunter/production.env
sudo sed -i "s/replace_with_separate_backup_encryption_key/$BACKUP_KEY/" /etc/deal-hunter/production.env
sudo sed -i "s/dealhunter.duckdns.org/YOUR_SUBDOMAIN.duckdns.org/" /etc/deal-hunter/production.env

sudo chown root:10001 /etc/deal-hunter/production.env
sudo chmod 640 /etc/deal-hunter/production.env
```

### 4.2 Start Compose Stack
```bash
cd /opt/deal-hunter-bot
docker compose -f deploy/compose.yaml build app
docker compose -f deploy/compose.yaml up -d
```

### 4.3 Setup Host Watchdog Timer
```bash
sudo cp deploy/deal-hunter-watchdog.service /etc/systemd/system/
sudo cp deploy/deal-hunter-watchdog.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now deal-hunter-watchdog.timer
```

---

## 5. Post-Deployment Verification

Run the verification harness:
```bash
python3 scripts/check_deployment.py --domain YOUR_SUBDOMAIN.duckdns.org
```

Once verified:
1. Open `https://YOUR_SUBDOMAIN.duckdns.org` in your browser.
2. Initialize admin password if prompted via `reset_dashboard_login.py`.
3. In dashboard Settings:
   - Enter your fresh Telegram `BOT_TOKEN`
   - Test Bot Token via "Test API Token" (verifies Telegram `getMe`)
   - Confirm target channels and private test channel.
