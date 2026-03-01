# GCE VM Deployment Guide

This guide documents how to deploy the AI Hotel Concierge on a Google Compute Engine VM. Cloud Run was ruled out because its network blocks inbound UDP, which is required for Daily.co's WebRTC media plane.

---

## Why GCE instead of Cloud Run

- Cloud Run only accepts inbound HTTP traffic on the configured port — inbound UDP is blocked
- `daily-python`'s WebRTC media plane requires UDP for SRTP audio
- Signaling (joining a room, participant presence) works on Cloud Run, but audio never flows
- GCE VMs have a full network interface with unrestricted TCP/UDP access

---

## Architecture

```
GCE VM (e2-medium, asia-south1-a)
├── Docker container (concierge)   → port 8080
├── Cloud SQL Auth Proxy           → /cloudsql socket (systemd service)
└── Firewall rule                  → allows TCP 8080 inbound
```

---

## Prerequisites

- GCP project with Compute Engine API enabled
- Docker image pushed to `gcr.io` (via existing Cloud Build pipeline)
- Cloud SQL instance running in the same region

---

## Step 1 — Create the VM

In Cloud Console: **Compute Engine → VM instances → Create Instance**

| Setting | Value |
|---|---|
| Name | `concierge-vm` |
| Region | `asia-south1` |
| Zone | `asia-south1-a` |
| Machine type | `e2-medium` |
| Boot disk | Debian 12, 20GB |
| Access scopes | Allow full access to all Cloud APIs |

---

## Step 2 — Open port 8080

**VPC Network → Firewall → Create Firewall Rule:**

| Setting | Value |
|---|---|
| Name | `allow-concierge-8080` |
| Direction | Ingress |
| Action | Allow |
| Targets | Apply to all (or specified target tags) |
| Source IPv4 ranges | `0.0.0.0/0` |
| Protocols and ports | TCP `8080` |

If using target tags, add the tag to the VM:
```bash
gcloud compute instances add-tags concierge-vm \
  --zone=asia-south1-a \
  --tags=concierge-server
```

---

## Step 3 — Install Docker on the VM

SSH into the VM (Cloud Console → VM instances → SSH button), then:

```bash
curl -fsSL https://get.docker.com | sh && \
sudo usermod -aG docker $USER && \
newgrp docker
```

---

## Step 4 — Set up Cloud SQL Auth Proxy

The container uses a Unix socket to connect to Cloud SQL. The proxy must run on the VM and the socket directory must be mounted into the container.

```bash
# Download proxy
curl -o cloud-sql-proxy https://storage.googleapis.com/cloud-sql-connectors/cloud-sql-proxy/v2.14.1/cloud-sql-proxy.linux.amd64
chmod +x cloud-sql-proxy

# Create socket directory
sudo mkdir /cloudsql
sudo chmod 777 /cloudsql
```

### Run as a systemd service (auto-restarts on reboot)

```bash
sudo nano /etc/systemd/system/cloud-sql-proxy.service
```

Paste (replace `<YOUR_VM_USERNAME>` with output of `whoami`):

```ini
[Unit]
Description=Cloud SQL Auth Proxy
After=network.target

[Service]
ExecStart=/home/<YOUR_VM_USERNAME>/cloud-sql-proxy --unix-socket /cloudsql imposing-terra-488814-b8:asia-south1:ai-hotel-concierge-db
Restart=always
User=root

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable cloud-sql-proxy
sudo systemctl start cloud-sql-proxy
```

---

## Step 5 — Pull the Docker image

```bash
gcloud auth configure-docker gcr.io
docker pull gcr.io/imposing-terra-488814-b8/github.com/akulgod/ai-hotel-concierge@sha256:cdc32e5a85600aa071b4814d3576994237d2d0c6b0bfeabcb3d4bfc37aa1e2d6
```

---

## Step 6 — Create .env file

```bash
nano .env
# Paste all environment variables, save with Ctrl+X → Y → Enter
```

The `DATABASE_URL` should use the Unix socket format:
```
DATABASE_URL=postgresql://postgres:<password>@/hotel_concierge?host=/cloudsql/imposing-terra-488814-b8:asia-south1:ai-hotel-concierge-db
```

---

## Step 7 — Run the container

```bash
docker run -d \
  --restart=always \
  --name concierge \
  -p 8080:8080 \
  --env-file .env \
  -v /cloudsql:/cloudsql \
  gcr.io/imposing-terra-488814-b8/github.com/akulgod/ai-hotel-concierge@sha256:cdc32e5a85600aa071b4814d3576994237d2d0c6b0bfeabcb3d4bfc37aa1e2d6
```

The `-v /cloudsql:/cloudsql` flag mounts the Cloud SQL socket into the container.

### Verify it started

```bash
docker logs concierge
```

Look for:
```
[ DB       ] ✓  Connected
[ OpenAI   ] ✓  Connected
[ Sarvam   ] ✓  Reachable
```

---

## Step 8 — Test

```bash
curl -X POST http://<EXTERNAL_IP>:8080/join \
  -H "Content-Type: application/json" \
  -d '{"guest name": "Test", "room number": "101"}'
```

Open the returned `room_url` in a browser to test audio.

---

## Known limitation — HTTPS

The VM serves over plain HTTP. Browsers block microphone access on non-HTTPS pages, so guests cannot use the voice agent via the raw IP URL. A domain with SSL (e.g. DuckDNS + Caddy) is needed for guest-facing use.

**TODO**: Set up DuckDNS subdomain + Caddy reverse proxy for HTTPS.

---

## Updating the deployment

When a new image is built and pushed via Cloud Build, redeploy on the VM:

```bash
docker pull <NEW_IMAGE_URI> && \
docker stop concierge && \
docker rm concierge && \
docker run -d --restart=always --name concierge -p 8080:8080 --env-file .env -v /cloudsql:/cloudsql <NEW_IMAGE_URI>
```
