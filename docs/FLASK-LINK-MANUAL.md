# Bee Node ↔ Queen Bee Watch: link manual

How the hive Raspberry Pi sends its readings, sound analysis, recordings and
health reports to the Flask app on the laptop. What was changed, where
everything is stored, and how to build it again on another Pi or laptop.

The technical contract between the two programs is in
[FLASK-API.md](FLASK-API.md). This manual is the plain-English version.

*Started 25 October 2026. Last updated 12 December 2026.*

---

## 1. The system in one picture

The Pi sits beside the hive. It measures the air, records the bees, and works
out what the sound looks like. Then it sends everything to two places: Google
Drive (as before) and the laptop (new).

```
 Raspberry Pi 5  (raspberrypi, 100.93.65.11)          Laptop  (saba, 100.69.88.45)
 ───────────────────────────────────────────          ────────────────────────────
 BME280: temperature, humidity, pressure  ─┐          Flask app: Queen Bee Watch
 SGP40:  air quality (VOC)                 ├─ every ─► dashboard + database
 AudioMoth: 5-minute recordings            │  30 s     recordings in instance\audio\1
 health report (disk, Wi-Fi, Drive...)    ─┘  over     Pi health card
                                              Tailscale
            │
            └──► Google Drive  IoT/pi5-node-01/<date>/   (unchanged)
```

### What goes to the laptop

| Data | How often | Size |
| --- | --- | --- |
| Sensor readings | Every sample (set in Drive `config.ini`; now every 3 minutes) | Tiny |
| Sound analysis | One row per recording: loudness, main frequency, top 5 frequencies | Tiny |
| Recordings | Each 5-minute WAV file (16 kHz, mono), only while the dashboard switch is on | About 9.2 MB each |
| Health report | Every 15 minutes | Tiny |

**If the laptop is off,** the Pi keeps everything in a waiting list (the
"outbox") and sends it when the laptop comes back. Nothing is lost.

---

## 2. Where the audio files are stored

A recording can be in up to three places. It is deleted from the Pi only when
the other places have it.

| Place | Folder | Kept for |
| --- | --- | --- |
| **Pi** (while recording) | `~/Downloads/bee-node-main/var/spool/audio/<name>.WAV.part` | Until the 5 minutes are up. Then `.part` is removed from the name. |
| **Pi** (finished) | `~/Downloads/bee-node-main/var/spool/audio/<name>.WAV` | Until it is on Drive **and** (if the switch is on) on the laptop. Then it is deleted. |
| **Google Drive** | `IoT/pi5-node-01/<YYYY-MM-DD>/audio/<name>.WAV` | Forever. This is the permanent copy. |
| **Laptop** | `SensorData\instance\audio\1\<name>.WAV` (the `1` is the hive number) | Forever, until you delete them. Limit: `AUDIO_MAX_STORAGE_GB` in the laptop's `.env` (default 5 GB). |

* File names are the local start time, for example `20261212_175338.WAV` =
  12 December 2026, 5:53:38 pm (New Zealand time).
* Play one in the browser on the laptop:
  `http://localhost:5000/api/v1/hives/1/recordings/20261212_175338.WAV`
* List the last day's recordings:
  `http://localhost:5000/api/v1/hives/1/recordings?hours=24`
* The Pi keeps a free-space floor (`min_free_disk_pct: 10` in `config.yaml`).
  If the card drops below 10 % free, the Pi deletes recordings that are already
  on Drive, even if the laptop does not have them yet. Keeping the Pi alive wins.
* When the dashboard's recordings switch is **off**, or the laptop's storage is
  full, recordings are not sent to the laptop and not kept for it. They still
  go to Drive, and are deleted from the Pi after that as usual.

---

## 3. Key facts

| | |
| --- | --- |
| Pi Tailscale address | `100.93.65.11` (name: raspberrypi) |
| Laptop Tailscale address | `100.69.88.45` (name: saba) |
| Tailscale account | SabaMustafa@github |
| Flask address (from the Pi) | `http://100.69.88.45:5000` |
| Flask address (on the laptop) | `http://localhost:5000` |
| IoT node code | `github.com/SabaMustafa/IoT_node` (private), branch `flask-forwarding` |
| Flask code | `github.com/SabaMustafa/SensorData`, branch `pi-health` |
| Original IoT code | `github.com/mabiran/bee-node`. Belongs to Mohammad (Amin) BarzegarTabrizi. **Never push to it.** |
| Running folder on the Pi | `/home/saba/Downloads/bee-node-main` |
| Work folder on the Pi | `/home/saba/projects/bee-node` |
| Backup (before any changes) | `/home/saba/backups/bee-node-live-20261025-1542.tar.gz` |
| Pi settings file | `.env` in the running folder: `FLASK_URL` and `FLASK_API_KEY` |
| API key | Must be the same on both sides: `DEFAULT_HIVE_API_KEY` on the laptop, `FLASK_API_KEY` on the Pi |
| SSH into the Pi | `ssh saba@100.93.65.11` from the laptop (Tailscale SSH, works from anywhere) |

---

## 4. What was done, in order

1. **Compared the code copies.** The running copy (`Downloads/bee-node-main`),
   the project folder, and the original GitHub repo had the same code:
   commit `18b6511`.
2. **Made a backup.** The whole running folder (code, settings and all data)
   went to `~/backups/bee-node-live-20261025-1542.tar.gz` (160 MB).
3. **Gave the Pi its own GitHub key.** A new SSH key only for SabaMustafa
   (`~/.ssh/id_ed25519_saba`, host alias `github-saba`). The old key for
   mabiran was not changed.
4. **Copied the code to your GitHub.** The original code, with all its commits
   and the original author's name, went to `SabaMustafa/IoT_node`. You made
   the repo private.
5. **Wrote the Flask changes.** New endpoints for sound analysis and
   recordings. You merged them into SensorData `main` (pull request #1).
6. **Found that the Pi cannot reach the laptop on AUTwifi.** The university
   Wi-Fi blocks devices from talking to each other.
7. **Installed Tailscale on both.** The Pi and laptop now have fixed private
   addresses that work on any network. Key expiry is off for the Pi.
8. **Wrote the Pi sender** (`flask-forwarding` branch in IoT_node), put it in
   the running folder, and restarted the service. The first test sent 95
   readings, 187 analysis rows and 31 recordings.
9. **Fixed Drive uploads stopping after a Wi-Fi drop.** Tailscale had taken
   over the Pi's DNS. Fixed with `sudo tailscale set --accept-dns=false`.
10. **You added a recordings on/off switch** and a storage limit to the Flask
    app. The Pi was taught to respect them (commit `ed3b392`).
11. **Added a health report.** Every 15 minutes the Pi sends disk space, Wi-Fi
    signal, Drive status, queue sizes and temperature. The dashboard shows it
    as a "Pi health" card with warnings (Flask branch `pi-health`).
12. **Prepared for the real hive.** Tailscale SSH turned on, so you can log in
    to the Pi from the laptop without a monitor.

---

## 5. Changes in the IoT node code (Pi)

Repo `SabaMustafa/IoT_node`, branch `flask-forwarding`. Drive uploads work as
before. The new part only starts when `FLASK_URL` is set.

| File | | What changed |
| --- | --- | --- |
| `src/iot_node/cloud/flask_forward.py` | new | The sender. It keeps the waiting list in `var/state/flask_outbox.db`, and sends readings first, then analysis, then recordings. It skips anything already sent, and also sends old rows still in the CSV files on the card. It asks the laptop whether recordings are wanted before sending any. |
| `src/iot_node/health_report.py` | new | Reads disk space, CPU temperature, uptime and Wi-Fi signal for the health report. |
| `src/iot_node/main.py` | changed | Adds each new reading and analysis to the waiting list. Runs the sender every 30 seconds and the health report every 15 minutes. New command `iot-node forward`. `iot-node status` shows the Flask queue. |
| `src/iot_node/cloud/uploader.py` | changed | Before it deletes a recording that is already on Drive, it asks "does the laptop have it yet?" If not, it keeps the file. When the card is nearly full, freeing space still wins. |
| `src/iot_node/state.py` | changed | Remembers when the last Drive upload worked, for the health report. |
| `src/iot_node/config.py`, `config.yaml` | changed | New `flask:` settings: address, key, hive number, how often to send, audio on/off, backfill on/off, health report interval. |
| `.env.example` | changed | Shows `FLASK_URL` and `FLASK_API_KEY`. |
| `tests/test_flask_forward.py`, `tests/test_health_report.py` | new | Tests for all of the above. |
| `docs/FLASK-API.md` | new | The technical contract between the Pi and Flask. |

### How the Pi reacts to the laptop's answers

| Laptop answers | Pi does |
| --- | --- |
| 200 or 201 (OK) | Marks it sent. |
| 400 (bad data) | Marks only that item refused. Does not try again. |
| 404 (no such endpoint) | Keeps that type waiting. Still sends the other types. |
| 401 or 403 (wrong key) | Stops and tries again later. Fix the key. |
| 403 on a recording | The recordings switch is off. Stops sending recordings. |
| 507 on a recording | The laptop's recordings storage is full. Stops sending recordings. |
| No answer, or 500 | Stops and tries again in 30 seconds. |

---

## 6. Changes in the Flask code (laptop)

Repo `SabaMustafa/SensorData`. The old readings were not touched. New tables
are created by themselves when `run.py` starts.

**In `main`** (pull request #1):

| File | What changed |
| --- | --- |
| `app/api/routes.py` | New endpoints for sound analysis and recordings. Readings with the same time are no longer saved twice. |
| `app/models.py` | New tables `AudioRecording` and `AudioAnalysis`. |
| `config.py` | `AUDIO_DIR` (where WAV files are saved, default `instance\audio`) and `MAX_AUDIO_MB` (largest single file, default 500). |
| `tests/test_audio_api.py` | Tests. |

**Your own branches** `recordings-switch` → `home-page` → `sign-in-protection`:
the recordings on/off switch, the storage limit (`AUDIO_MAX_STORAGE_GB`), a
home page, and sign-in for the dashboard and the GET endpoints.

**In `pi-health`** (built on `sign-in-protection`):

| File | What changed |
| --- | --- |
| `app/models.py` | New table `PiHealthReport`. |
| `app/api/routes.py` | `POST` and `GET /api/v1/hives/1/health`; the status endpoint includes the Pi's health. Turns a report into warnings. |
| `config.py` | `PI_HEALTH_STALE_MINUTES` (35: "not reporting" after two missed reports) and `PI_HEALTH_KEEP_DAYS` (30). |
| `app/templates/dashboard.html`, `app/static/js/dashboard.js`, `app/static/css/style.css` | The "Pi health" card. |
| `tests/test_pi_health.py` | Tests. |

### Endpoints the Pi uses

| Method | Address | Used for |
| --- | --- | --- |
| POST | `/api/v1/hives/1/readings` | Sensor readings (needs key) |
| POST | `/api/v1/hives/1/audio-analysis` | Sound analysis (needs key) |
| GET | `/api/v1/hives/1/settings` | Is the recordings switch on? Is storage full? (needs key) |
| PUT | `/api/v1/hives/1/recordings/<file>.WAV` | One recording (needs key) |
| POST | `/api/v1/hives/1/health` | Health report (needs key) |

### Endpoints for you (signed in)

| Method | Address | Used for |
| --- | --- | --- |
| GET | `/api/v1/hives/1/audio-analysis?hours=24` | List the analysis |
| GET | `/api/v1/hives/1/recordings?hours=24` | List the recordings |
| GET | `/api/v1/hives/1/recordings/<file>.WAV` | Play or download one recording |
| GET | `/api/v1/hives/1/health` | The latest health report and its warnings |

### What the Pi health card warns about

| Warning | When |
| --- | --- |
| Not reporting (critical) | No report for 35 minutes |
| Disk low | Under 20 % free (warning), under 10 % (critical) |
| Google Drive uploads have stopped (critical) | Files waiting and nothing uploaded for 24 hours, or twice the upload interval if that is longer |
| CPU hot | 70 °C (warning), 80 °C (critical) |
| Weak Wi-Fi (warning) | Signal below −80 dBm |
| Sensors (warning) | A sensor error, or sensors not found |

---

## 7. Set up the system on a new Pi

Commands go in a terminal on the new Pi. Lines that start with `#` are notes.

> **Replace or add?** These steps replace the Pi on the same hive (hive 1).
> A second hive with its own Pi also needs a different device name on the Pi
> and a second hive in the Flask app. The Flask app cannot add a hive from the
> dashboard yet, so ask for help with that part.

### Part A: Prepare the Pi

1. **Install Raspberry Pi OS (64-bit)** with Raspberry Pi Imager. Set the user
   name to `saba` and connect it to Wi-Fi.
2. **Connect the hardware.**
   * BME280 and SGP40: VCC to pin 1 (3.3 V, **not** 5 V), GND to pin 6, SDA to
     pin 3, SCL to pin 5.
   * AudioMoth: a USB data cable (not charge-only), AudioMoth-USB-Microphone
     firmware, switch on **USB/OFF**.
3. **Update the system.**
   ```
   sudo apt update && sudo apt full-upgrade -y
   sudo reboot
   ```

### Part B: Get the code from GitHub

1. **Make a GitHub key on the new Pi.**
   ```
   ssh-keygen -t ed25519 -C "saba-new-pi" -f ~/.ssh/id_ed25519_saba
   cat ~/.ssh/id_ed25519_saba.pub
   ```
   Copy the line it prints. On GitHub (signed in as SabaMustafa):
   **Settings → SSH and GPG keys → New SSH key**. Paste it and save.
2. **Tell the Pi to use this key for GitHub.**
   ```
   cat >> ~/.ssh/config <<'EOF'
   Host github-saba
       HostName github.com
       User git
       IdentityFile ~/.ssh/id_ed25519_saba
       IdentitiesOnly yes
   EOF
   ssh -T git@github-saba
   # it should say: Hi SabaMustafa!
   ```
3. **Download the code.**
   ```
   git clone -b flask-forwarding git@github-saba:SabaMustafa/IoT_node.git ~/iot-node
   cd ~/iot-node
   ```
   After `flask-forwarding` is merged into `main`, leave out `-b flask-forwarding`.

### Part C: Install the node

1. **Run the installer.**
   ```
   ./install.sh
   ```
   It installs the packages and Python, turns on I2C for the sensors, sets up
   rclone and the Google Drive sign-in, and installs the services so the node
   starts at boot. Follow what it says on screen for the Google sign-in.
2. **Check the sensors and microphone.**
   ```
   .venv/bin/iot-node sample        # sensor values
   .venv/bin/iot-node audio-test    # finds the AudioMoth
   ```

### Part D: Connect to the laptop

1. **Install Tailscale and sign in.**
   ```
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up --ssh --accept-dns=false
   ```
   Open the link it prints and sign in with the **same account** as the laptop
   (SabaMustafa@github).
   * `--ssh` lets you log in to the Pi from the laptop with no monitor.
   * `--accept-dns=false` stops Tailscale taking over the Pi's DNS. Without
     it, Drive uploads can stop after a Wi-Fi drop.
2. **Turn off key expiry.** Go to `login.tailscale.com/admin/machines`, click
   **⋯** next to the new Pi, then **Disable key expiry**. Without this the Pi
   logs out after 180 days.
3. **Check that the Pi can reach the laptop.**
   ```
   curl http://100.69.88.45:5000/api/v1/health
   # it should say: "status":"ok"
   ```
   The laptop must be on, with Tailscale and `python run.py` running.
4. **Add the laptop's address and key.**
   ```
   cat > ~/iot-node/.env <<'EOF'
   FLASK_URL=http://100.69.88.45:5000
   FLASK_API_KEY=put-the-same-key-as-the-laptop-here
   EOF
   chmod 600 ~/iot-node/.env
   ```
5. **Send once, then restart the service.**
   ```
   cd ~/iot-node
   .venv/bin/iot-node forward
   sudo systemctl restart iot-node
   systemctl status iot-node --no-pager | head -5
   ```
   You should see **active (running)**. Within 15 minutes the dashboard's Pi
   health card shows the first report.

### Part E: Before taking it to the hive

1. **Save the hive's Wi-Fi (or phone hotspot).** The Pi only knows the
   networks it has been told about.
   ```
   sudo nmcli connection add type wifi con-name hive ssid "NETWORK-NAME" \
       wifi-sec.key-mgmt wpa-psk wifi-sec.psk "PASSWORD"
   nmcli connection show          # "hive" should be listed
   ```
2. **Test SSH from the laptop:** `ssh saba@100.93.65.11` (use the new Pi's
   Tailscale address).
3. **Reboot test.** `sudo reboot`, wait two minutes, and check that the
   dashboard gets new readings and the Pi health card says all good.
4. **Shut it down cleanly** before unplugging: `sudo shutdown now`. Wait for
   the green light to stop blinking.

---

## 8. Set up the Flask app on a new laptop

Commands go in Command Prompt or PowerShell on Windows.

1. **Install Python 3.13 and Git** from python.org and git-scm.com.
2. **Download the code.**
   ```
   git clone https://github.com/SabaMustafa/SensorData.git
   cd SensorData
   git checkout pi-health
   ```
   After `pi-health` is merged into `main`, skip the `checkout` line.
3. **Make the Python environment.**
   ```
   py -3.13 -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
4. **Copy the files that are not on GitHub.**
   * `.env`: copy `.env.example` to `.env` and set `DEFAULT_HIVE_API_KEY`.
     Set it **before the first start**, because it is saved when the database
     is created. Also set `AUDIO_MAX_STORAGE_GB` if 5 GB of recordings is not
     right for this laptop.
   * `models\best.pt`: the queen detection model.
   * Optional: `instance\` from the old laptop, to keep old data and recordings.
5. **Test and start.**
   ```
   .venv\Scripts\python -m pytest
   python run.py
   ```
6. **Allow it through the firewall.** When Windows asks, allow Python on
   **Private and Public** networks.
7. **Install Tailscale** from `tailscale.com/download/windows` and sign in with
   the same account. The new laptop gets a **new** `100.x.x.x` address, so put
   it in `FLASK_URL` in the Pi's `.env`, then restart the service on the Pi.
8. **Stop the laptop from sleeping.** Settings → System → Power → "When
   plugged in, put my device to sleep after: Never".

---

## 9. Checking on the Pi

### At the hive, with no monitor

| Check | How |
| --- | --- |
| Everything at a glance | The dashboard's **Pi health** card: all good, warnings, or "not reporting". |
| Is the Pi online? | The Tailscale app on the laptop or phone: raspberrypi shows as connected. |
| Look inside | `ssh saba@100.93.65.11` from the laptop, then the commands below. |
| Without the laptop | Google Drive: new files in `IoT/pi5-node-01/<today>/`, and `IoT/master_log.csv`. |

### Commands on the Pi

```
cd ~/Downloads/bee-node-main && .venv/bin/iot-node status
journalctl -u iot-node --since "1 hour ago" | grep -i flask
df -h /
```

In `iot-node status`, the `flask:` lines show what has been sent and what is
waiting. `sent` should grow and `pending` should stay small. After the laptop
has been off for a while, `pending` is large at first and then drops.

---

## 10. Problems and fixes

| You see | Likely reason | Fix |
| --- | --- | --- |
| Pi health says "not reporting" | Pi is off, has no Wi-Fi, or Tailscale is off on one side | Check the Tailscale app. If the Pi is not connected, check its power and Wi-Fi at the hive. |
| `pending` keeps growing on the Pi | The laptop cannot be reached | Start `python run.py`. Check Tailscale on the laptop. Check the firewall. |
| "Google Drive uploads have stopped" | No internet, or DNS broken | SSH in and run `ping -c 2 google.com`. If the name does not resolve: `sudo tailscale set --accept-dns=false`. |
| "Disk low" | Recordings piling up on the Pi | Usually Drive uploads stopped (see above). Recordings wait on the card until they reach Drive. |
| Pi log says "API key refused" | Keys do not match | Make `FLASK_API_KEY` on the Pi equal `DEFAULT_HIVE_API_KEY` on the laptop, then restart the Pi service. |
| Pi log says "flask has no /recordings" | The laptop runs old Flask code | Check out the right branch on the laptop and restart `run.py`. |
| Laptop disk filling up | Recordings take about 110 MB per recording hour | Turn the recordings switch off on the dashboard, lower `AUDIO_MAX_STORAGE_GB`, or move old files out of `instance\audio\1`. |
| Laptop address changed | New laptop, or Tailscale reinstalled | Put the new address in the Pi's `.env`, then `sudo systemctl restart iot-node`. |

---

## 11. Undo and restore

**Stop sending to the laptop (keep everything else).** Remove the `FLASK_URL`
line from the Pi's `.env`, then restart. Google Drive uploads continue.

```
sudo systemctl restart iot-node
```

**Go back to exactly how the Pi was before any changes.**

```
sudo systemctl stop iot-node
mv ~/Downloads/bee-node-main ~/Downloads/bee-node-main.new
tar -xzf ~/backups/bee-node-live-20261025-1542.tar.gz -C ~/Downloads
sudo systemctl start iot-node
```

Data collected after 25 October is in `bee-node-main.new/var` if you need it.

**Flask app.** The version before any of this is commit `4d75d0a` in
SensorData. The new tables do not harm the old code.

---

*Bee Node was developed by Mohammad (Amin) BarzegarTabrizi. The link to Queen
Bee Watch was added from 25 October 2026.*
