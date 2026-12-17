# BiometricAttendance User Manual
### *A Simple, Step-by-Step Guide (Written for Anyone to Understand!)*

Welcome! This guide will teach you everything you need to know to use **BiometricAttendance**—even if you have never used a program like this before.

---

## 1. What Does This App Do?

Think of **BiometricAttendance** like unlocking a smartphone with your face—except instead of unlocking a phone, it **writes down what time people arrive at work (Check In) and what time they leave (Check Out)**.

- **It works 100% offline:** Everything stays safely on this computer. Nothing is sent to the internet.
- **No "buddy punching":** Because the computer checks your real face with the webcam, nobody can sign in for someone else.
- **Two main parts:**
  1. **The Main Screen (Kiosk):** Used every day by everyone to check in and check out.
  2. **The Admin Area:** A password-protected area for the person in charge to add new people, mark sick days, fix mistakes, and print monthly reports.

---

## 2. How to Start the App

1. Open the **Project_BiometricAttendance** folder on the computer.
2. Find the file named **`Start Attendance.bat`** and **double-click** it.
3. Wait a few seconds for the big window to pop up.

> **Tip:** If a small box pops up saying **"The Biometric Attendance application is already open"**, that means the app is already running! Look at the bottom bar of your Windows screen (the taskbar) to find it.

---

## 3. Looking at the Main Screen (The Kiosk)

When the app opens, you will see:

- **Top Bar (Dark Blue):**
  - Left side: The clinic's name and location.
  - Right side: The live **clock and date**, plus a button called **`Admin`**.
- **Left Side (Camera Box):**
  - Live video from the webcam.
  - Below the video is a **Message Banner** that tells you what to do (for example: *"Look at the camera to Check In / Check Out"*).
- **Right Side (`Today's Attendance Board`):**
  - A list of all staff members, their **Morning** (In / Out) times, **Evening** (In / Out) times, and their **Status** (like *On time*, *Late*, or *On leave*).
  - At the top right of this board, it shows how many people are **Present** today (for example, `Present: 4 / 8`).
  - This board updates itself automatically every **30 seconds**.

---

## 4. How to Check In or Check Out (Everyday Use)

Follow these easy steps every time you arrive or leave:

1. **Stand in front of the webcam — one person at a time!**
   - Make sure your whole face is clearly visible (no masks, sunglasses, or bright lights shining directly behind you).
2. **Do the quick head-turn check (if turned on):**
   - Sometimes the blue banner will ask you to **turn your head slightly LEFT or RIGHT**.
   - This is called a **Liveness Check**. It proves you are a real person standing there and not a printed photograph!
3. **Wait for the 3-second countdown:**
   - Once the camera knows it is you, the banner will turn blue and say:
     `Recognised: [Your Name] — CHECK IN / CHECK OUT`
     `Confirming in 3... 2... 1...`
   - **Made a mistake?** Click the red **`Cancel`** button before the countdown hits zero!
4. **Check the color of the result banner!**
   After 3 seconds, your attendance is saved and a colored message appears for 6 seconds:
   - **Green:** Awesome! You are on time, or you checked out normally.
   - **Red:** You are late (it will tell you how many minutes late) — OR the camera didn't recognize your face.
   - **Amber (Yellow/Orange):** A friendly warning! For example:
     - You are leaving a bit early.
     - You were marked "On leave" today, so why are you here?
     - You just punched a moment ago! (The app makes you wait **60 seconds** before punching again so you don't accidentally punch twice.)

---

## 5. Opening the Admin Area (For the Person in Charge)

The **`Admin`** button in the top-right corner is for managing staff, fixing mistakes, and making reports.

### First-Time Password Setup
1. Click **`Admin`** (top-right corner of the main screen).
2. The very first time you open it, the app will ask you to **create a secret Admin password** (at least **6 characters** long).
3. Type it twice and save it somewhere safe!

### Logging In Later
- Click **`Admin`** and type your password.
- **Careful!** If you type the wrong password **5 times in a row**, the Admin button locks for **60 seconds** to keep things safe. Just wait 1 minute and try again.

Inside the Admin window, you will see **7 tabs** across the top. Let's walk through each one!

---

## 6. Tab 1: `Staff & Enrolment` (Adding People & Scanning Faces)

Before the camera can recognize someone, you need to add them to the list and scan their face.

### Step A: Add a New Person
1. Click **`+ Add Staff`**.
2. Fill in their details:
   - **Full Name \*** (required)
   - **Emp Code** (optional ID number) and **Phone** (optional)
   - **Joining Date** (written as `YYYY-MM-DD`, like `2026-12-17`)
   - **Assigned Shifts:** Choose `Both`, `Morning`, or `Evening`.
   - **Weekly Off:** Choose their regular day off (like `Sunday`) or `None`.
3. **Important — Permission Checkbox:**
   - Before scanning anyone's face, they must sign a permission form (you can use `CONSENT_TEMPLATE.md` in the folder).
   - Tick **`Biometric Consent Recorded (DPDP Act)`** and type the **Consent Date**.
   - *Note: If you don't tick this box, the app will not let you scan their face or let them punch in!*
4. Click **`Save`**.

### Step B: Scan Their Face (`Enrol Face (Webcam)`)
1. Click on the person's name in the table so it is highlighted.
2. Click the blue **`Enrol Face (Webcam)`** button.
3. Have the person sit in front of the camera in normal room lighting. Wait until the status text turns green, then click **`Capture Frame`** for all **6 poses**:
   - `1/6: Look straight at camera`
   - `2/6: Turn head slightly LEFT`
   - `3/6: Turn head slightly RIGHT`
   - `4/6: Tilt head slightly UP`
   - `5/6: Tilt head slightly DOWN`
   - `6/6: Natural smile / straight`
4. After the 6th photo, a box will say **"Saved 6 face samples"**! They are now ready to use the kiosk.

### Other Buttons on This Tab
- **`Edit Selected`:** Change someone's name, shift, weekly off, or consent checkbox.
- **`Toggle Active`:** If someone stops working here, mark them *Inactive* (you'll be asked to type a short reason). Their old records stay safe!
- **`Delete Biometric Data`:** Permanently deletes a person's saved face data and enrolment photos if they ask to remove them, while keeping their attendance history.

---

## 7. Tab 2: `Manual Punch & Audit` (Fixing Mistakes)

What if the power went out, or someone forgot to check out? You can fix it here!

1. Under **Add / Correct Attendance Punch**, pick the **Staff** member.
2. Enter the **Date** (`YYYY-MM-DD`) and pick the **Shift** (`Morning` or `Evening`).
3. Type the **Check-In** and **Check-Out** times (`HH:MM:SS`, using 24-hour time like `13:00:00` for 1:00 PM).
4. Type a **Reason** (required! For example: *"Forgot to punch out"* or *"Power cut"*).
5. Click **`Save Manual Punch`**.

Below the form is the **Audit Log**. It keeps an unchangeable history of every manual edit made, so everything stays honest and transparent.

---

## 8. Tab 3: `Flagged Attempts` (Checking Failed Scans)

Whenever the camera rejects someone (like an unknown face or a failed head-turn check), it saves a snapshot here so you can check what happened.

1. Click any row in the list to see the **photo** on the right.
2. You can:
   - Click **`Mark Reviewed`** once you have looked at it and know it's nothing to worry about.
   - Click **`Assign & Create Manual Punch`** if the camera just failed to recognize a real staff member—this lets you pick who it was and count their check-in!
3. Uncheck **`Show unreviewed only`** if you want to see older attempts you already checked.

---

## 9. Tab 4: `Punch Photo Review` (Double-Checking Photos)

Want to make sure the person who punched in is really who they say they are?

1. Type a **Date** (`YYYY-MM-DD`), pick a **Staff** member (or `All`), and click **`Load Punches`**.
2. Click any punch in the table.
3. On the right side, you will see two photos side-by-side:
   - **Enrolment Reference** (the original photo taken when they signed up)
   - **Punch Snapshot** (the photo taken when they checked in or out)

---

## 10. Tab 5: `Leaves` (Marking Vacation or Sick Days)

1. Pick the **Staff** member.
2. Enter the **From** date and **To** date (`YYYY-MM-DD`). For a single day, use the same date in both boxes.
3. Choose the **Type** (`Casual`, `Sick`, `Earned`, `Unpaid`, or `Other`) and add an optional **Note** (like *"Doctor appointment"*).
4. Click **`Mark Leave`**.
5. To delete a leave day by mistake, click it in the table below and click **`Remove Selected Leave`**.

---

## 11. Tab 6: `Monthly Report` (Seeing & Saving Monthly Totals)

1. Pick the **Month** and **Year** at the top and click **`Generate Report`**.
2. The table shows each person's totals: **Present** days, **Late** entries, **Early** leaves, **Miss Out** (forgot to check out), leave counts (**CL**, **SL**, **EL**, **UL**, **Oth**), **Absent** days, **Hours** worked, and whether any **Manual** edits were made.
3. **See every single day:** **Double-click** any person's row to open a pop-up showing their exact In/Out times for every day of that month!
4. **Save to a file:**
   - Click **`Export CSV`** to save a simple spreadsheet file.
   - Click **`Export Excel (.xlsx)`** to save a nicely formatted Microsoft Excel file.
   - *Bonus:* On the **1st of every month**, the app automatically saves last month's reports inside the **`reports`** folder!

---

## 12. Tab 7: `Settings & Backup` (Customizing & Keeping Data Safe)

### Left Side: Settings
Here you can change:
- **Clinic Name** and **Subtitle / Location**
- **Shift Timings** (default Morning: `10:00` to `13:00`, Evening: `18:00` to `21:30`, Cutoff between shifts: `15:30`)
- **Grace Period** (how many minutes late is still okay, default `10`) and **Early-Leave Tolerance** (default `10` minutes)
- **Webcam Index** (`0` is the main camera; try `1` or `2` if you plugged in a second camera)
- **Photo Retention** (how many days punch photos are kept before auto-cleanup; default `90` days—attendance records are *never* deleted!)
- Checkboxes to turn **Active Liveness Challenge (head turn)** and **Auto-generate previous month report** on or off.
- Click **`Save Settings`** when done!

### Right Side: Security & Database Backups
- **`Change Admin Password`:** Pick a new Admin password anytime.
- **`Backup Database Now`:** Saves a spare copy of all your attendance data into the **`backups`** folder (like a spare save file in a video game! The app also makes one automatically every day and keeps the last 60).
- **`Restore from Backup...`:** If something ever goes wrong, you can load an older backup file. (Don't worry—it saves a safety copy of your current data first!)

---

## 13. Help! Something Went Wrong!

- **"Camera Unavailable" / Webcam not working:**
  - Make sure the webcam USB cable is plugged in tightly.
  - Close any other app that might be using the camera (like Zoom, Microsoft Teams, or the Windows Camera app).
  - The app tries to reconnect every 5 seconds on its own. If it still doesn't work, go to **Admin -> Settings & Backup** and try changing **Webcam Index** from `0` to `1`.
- **The camera says "Face not recognised" for a staff member:**
  - Make sure the room isn't too dark and there isn't a bright window right behind them.
  - Wipe the webcam lens gently if it's dusty.
  - Stand a little closer to the camera.
  - If it keeps happening, go to **Admin -> Staff & Enrolment** and run **Enrol Face (Webcam)** again in normal lighting.
- **Red warning banner inside Admin about the "PC system date":**
  - This means the computer's Windows clock or date is wrong (for example, it jumped back to an old year). Fix the date and time in Windows Settings right away so attendance times are recorded accurately!
