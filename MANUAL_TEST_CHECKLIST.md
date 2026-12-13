# Manual Webcam Test Checklist

Because automated tests run without a physical webcam, please complete this checklist on the clinic reception PC with the real USB/built-in webcam before going live.

| # | Test Scenario | Steps | Expected Outcome | Actual Outcome (Pass/Fail & Notes) |
|---|---|---|---|---|
| 1 | **Enrol 3 Staff** | Open Admin -> Staff & Enrolment -> Add 3 staff with consent ticked -> Enrol Face (6 poses each). | All 6 frames pass width (>=120px) & blur check; enrolment succeeds. | |
| 2 | **Correct Identification** | Each of the 3 enrolled staff steps in front of the camera, completes head turn (if liveness On), waits 3..2..1. | Correct name, action (CHECK IN / CHECK OUT), and green/red banner shown; Today's Board updates. | |
| 3 | **Cooldown Check** | Same person stands in front of camera again within 60 seconds. | Shows "Already punched. Wait Xs" without double-punching. | |
| 4 | **Unenrolled Person** | A 4th person (not enrolled) stands in front of the camera. | Shows "Face not recognised", does NOT record attendance, saves snapshot in Flagged Attempts. | |
| 5 | **Printed Photo Attack** | Hold a printed photo of an enrolled person still in front of the camera. | With Liveness On: fails head-turn / micro-motion check and logs `liveness_failed`. *(Record honestly if Liveness Off accepts it.)* | |
| 6 | **Phone Screen Photo/Video** | Hold a smartphone displaying a photo (or video) of an enrolled person. | Static photo fails Liveness. *(Note: a video replay of a head turn may fool basic yaw-based liveness — record honestly and verify it is visible in Punch Photo Review.)* | |
| 7 | **Low Light** | Dim reception lights and test recognition. | Should either recognise accurately or reject cleanly without false match to another person. | |
| 8 | **Glasses / Mask** | Enrolled person wears spectacles (and/or surgical mask). | Test if threshold `0.363` still recognises with glasses; mask typically causes rejection (expected). | |
| 9 | **Two People in Frame** | Two staff members stand side-by-side in front of the camera. | Shows "Multiple faces in frame — one person at a time" and refuses to punch. | |
| 10 | **Camera Unplugged Mid-Use** | Unplug the USB webcam while Kiosk is open, wait 5s, then plug it back in. | Friendly "Webcam disconnected. Reconnecting in 5s..." message, no crash; auto-recovers when plugged back in. | |
