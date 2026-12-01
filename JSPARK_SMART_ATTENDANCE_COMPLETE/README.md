# J-SPARK Smart Attendance Complete

A Flask-based school attendance application using SQLite, RFID UID registration and an ESP8266 device API.

## Important architecture note

GitHub is used to store and version the source code. The Flask application must run on a computer or a suitable Python hosting service. GitHub Pages cannot run Flask or SQLite.

This starter release runs locally on the same computer as the browser:
- Website: `http://127.0.0.1:5000`
- Flask API health check: `http://127.0.0.1:5000/api/health`

The ESP8266 must be able to reach the Flask computer over the same Wi-Fi/LAN. `127.0.0.1` is only the local computer itself; it is not an address the ESP8266 can use.

## Run on Windows

1. Install Python 3.10 or newer.
2. Open CMD in this project folder.
3. Run:

   ```bat
   py -m pip install -r requirements.txt
   py app.py
   ```

   If `py` is unavailable, use `python -m pip install -r requirements.txt` and `python app.py`.

4. Open `http://127.0.0.1:5000`.
5. On first launch, complete school setup. Choose a strong password of at least 10 characters.
6. Open **Devices** and copy the generated device key into your ESP8266 sketch. Do not commit this key to GitHub.

## CSV student import

Upload a UTF-8 CSV file with these headers:

```csv
student_number,full_name,rfid_uid
001,Jean Example,04A1B2C3
002,Marie Example,
```

`rfid_uid` can be left blank until cards are registered. To register a card, add/edit the student record with the card UID. In this initial release, use the manual student form to assign a UID.

## ESP8266 API

POST `/api/scan` with JSON `{"uid":"04A1B2C3"}` and HTTP header `X-Device-Key: YOUR_DEVICE_KEY`.

First scan of the day records arrival. Second scan records departure. Further scans are acknowledged as already complete. Unknown cards are rejected.

## Security

- The device key is generated randomly and stored in `instance/private_config.json`.
- The `instance/` folder is ignored by Git.
- Never paste a real private key into GitHub, screenshots, public chats or frontend JavaScript.
- This Flask development server listens on the local network so the ESP8266 can reach it. Use only on a trusted private Wi-Fi network, do not port-forward it or expose it to the public internet. For remote use, deploy behind HTTPS on a properly configured production host, add per-school accounts/authorization and secure device provisioning.
- The web UI's local Flask login protects the dashboard. Use a strong password and keep the computer account secure.

## Attendance rules in this release

- First valid card scan each day: arrival.
- Second valid scan: departure.
- Additional scans: no change.
- Late threshold is currently 08:00 local server time. Adjust in `app.py` if the school uses another threshold.
- Absence is calculated as enrolled students without an arrival record for the selected date.
