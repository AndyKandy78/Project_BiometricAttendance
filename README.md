# Utsav Eye Clinic & Surgery Centre — Offline Biometric Attendance System

A 100% offline Windows desktop attendance kiosk using webcam face recognition (OpenCV YuNet + SFace) to prevent proxy punching. All data stays on the clinic reception PC.

---

## 1. Quick Start (Running from Source)

1. **Install Python 3.10+** (already installed on this PC as Python 3.14).
2. **Install dependencies & download face models** (internet needed *only* for this one-time setup):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe setup_models.py
   ```
   *Manual model download URLs (if `setup_models.py` cannot reach GitHub):*
   - YuNet (`face_detection_yunet_2023mar.onnx`): `https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx`
   - SFace (`face_recognition_sface_2021dec.onnx`): `https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx`
   Place both `.onnx` files inside the `models\` folder.

3. **Start the app:** Double-click **`Start Attendance.bat`** (or run `python main.py`).
4. *(Optional)* **Build standalone Windows `.exe`:** Run `build_exe.bat` to create `dist\UtsavAttendance\UtsavAttendance.exe`.

---

## 2. First-Run Setup

1. When the Kiosk opens, click **Admin** (top right).
2. You will be asked to **create an Admin password** (minimum 6 characters). There is no default password—keep this password safe. (5 wrong attempts lock Admin for 60 seconds.)
3. Go to **Settings & Backup** to verify:
   - Clinic Name & Subtitle
   - Shift timings (defaults: Morning `10:00–13:00`, Evening `18:00–21:30`, Cutoff `15:30`, Grace `10 min`, Early-leave tolerance `10 min`)
   - Camera Index (`0` for default webcam)

---

## 3. Enrolling Staff

1. Obtain signed consent using **`CONSENT_TEMPLATE.md`**.
2. In **Admin -> Staff & Enrolment**, click **+ Add Staff**:
   - Enter Name, Joining Date, Assigned Shifts (`Morning`, `Evening`, or `Both`), and Weekly Off day.
   - Tick **Biometric Consent Recorded (DPDP Act)** and enter the consent date. *(The system blocks enrolment and punching if consent is not ticked.)*
3. Select the employee and click **Enrol Face (Webcam)**.
4. Capture **6 clear frames** following the on-screen pose prompts (Straight, Left, Right, Up, Down, Natural) under normal reception lighting.
5. **To remove biometric data:** Select the employee and click **Delete Biometric Data**. This permanently deletes their face embeddings and enrolment photos while keeping payroll/attendance history.

---

## 4. Daily Use (For Staff)

1. Stand in front of the webcam (one person at a time, face clearly visible).
2. If **Active Liveness** is On, turn your head slightly **LEFT** or **RIGHT** as prompted.
3. The screen shows: `Recognised: <Name> - CHECK IN / CHECK OUT, confirming in 3... 2... 1...` with a **Cancel** button.
4. After 3 seconds, the punch is saved and shown for 6 seconds:
   - **Green:** On time / Checked out normally
   - **Red:** Late entry (shows minutes after shift start)
   - **Amber:** Warning (early leaving, leave conflict, or 60-second repeat cooldown)
5. **Today's Attendance Board** on the right updates automatically every 30 seconds.

---

## 5. Leaves & Monthly Reports

- **Mark Leave:** Open **Admin -> Leaves**, choose staff, date range, leave type (`Casual`, `Sick`, `Earned`, `Unpaid`, `Other`), and click **Mark Leave**.
- **Monthly Report:** Open **Admin -> Monthly Report**, select Month & Year, click **Generate Report**.
  - **Double-click** any employee row to see their day-by-day In/Out times and status.
  - Click **Export CSV** (UTF-8 with BOM for Excel) or **Export Excel (.xlsx)** for a formatted printable sheet.
  - **Auto-report:** On the 1st of each month, the previous month's CSV & Excel reports are automatically saved in the `reports\` folder.
- **How days are counted:**
  - **Present:** Any day with at least one punch (even on a weekly-off day; if marked on leave and they still punch in, the punch wins and a conflict is shown).
  - **Marked Leave:** Marked leave day with no punch.
  - **Weekly Off:** Employee's configured weekly off day with no punch.
  - **Absent (Unmarked):** Past day on/after joining date with no punch, no marked leave, and not weekly off. *(Today with no punch yet is never marked absent.)*

---

## 6. Backups, Retention & Privacy

- **Automatic Backups:** A daily SQLite backup is saved to `backups\` (last 60 kept). Use **Backup Database Now** or **Restore from Backup...** in **Settings & Backup**.
- **Photo Retention:** Punch snapshots are stored in `photos\YYYY\MM\DD\` and automatically purged after **90 days** (configurable). Database attendance records are never purged.
- **Security & DPDP Act 2023:** Everything is stored locally in the application folder. **Enable Windows BitLocker** on the drive containing this folder and do not share the folder over the network.

---

## 7. Troubleshooting

- **Webcam not found / disconnected:** Check USB cable, close Zoom/Teams/Camera app if open. The kiosk retries every 5 seconds automatically. Try changing **Webcam Index** (`0`, `1`, `2`) in Admin -> Settings.
- **Poor recognition:** Re-enrol the employee under normal reception lighting with slight head angle variations; ensure the camera lens is clean and the person is close enough (face width >= 120 px).
- **System clock warning:** If Windows date/time resets (e.g. dead CMOS battery), Admin shows a red warning banner. Fix the Windows clock immediately.

---

## 8. Honest Limitations (Anti-Spoofing & Biometrics)

- **Liveness is a deterrent, not certified biometric PAD:** The active head-turn + micro-motion check stops casual static-photo spoofing (printed photo or still phone image), but it is **not** equivalent to hardware depth/IR liveness (ISO 30107-3) and can be defeated by a determined attacker replaying a pre-recorded video of a head turn.
- **Second line of defence:** Every accepted punch and rejected attempt saves a JPEG snapshot. Use **Admin -> Punch Photo Review** (side-by-side with the enrolment photo) and **Flagged Attempts** to spot proxy attempts.
- **Lighting & Masks:** Heavy backlighting, very dim light, or surgical masks covering the nose/mouth will reduce accuracy or cause rejections.
