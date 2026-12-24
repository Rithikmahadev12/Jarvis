# Veylit → Windows parity map

Veylit is Swift + SwiftUI, macOS 14+ and iOS. It cannot run on Windows, so the
notch is a rebuild in `jarvis_cat/notch.py`. This table is the contract: every
veylit feature is either ported, swapped for a Windows equivalent, or declared
mac-only. No row may silently disappear.

| veylit feature | source | status | where |
|---|---|---|---|
| Island that drops from the notch | `Island.swift`, `IslandViews.swift` | ported | `notch.py` — `geometry`, `slide_frames` |
| Peek then expand | `Island.swift` | ported | `NotchWindow.wake` → `open`, `peek_ms` |
| Slide easing | `Design.swift` | ported | `smooth()` ease in-out (spring not reproduced) |
| On/off switch for the notch | `App.swift` prefs | ported | `set_enabled`, `jarvis.config.json` `notch.enabled`, tray item |
| Quick note tile | `Cards.swift` | ported | `notch_cards.py` `note` |
| Clipboard shelf | `Clipboard.swift`, `ClipboardBoard.swift` | ported | `notch_cards.py` `clip`, model `clips` |
| Now-playing + transport | `Audio.swift`, `AudioOutputs.swift` | swapped | Windows SMTC session instead of MediaRemote; tile `media` |
| Audio output picker | `AudioOutputs.swift` | swapped | SMTC device list; no per-app routing |
| Clip previews | `ClipPreviews.swift` | ported | first 3 clips, truncated |
| Drop target on the island | `DropViews.swift`, `DropEngine.swift` | ported | tile `drop`, file paths onto the note/upload path |
| Drop over Bluetooth / near-share | `DropBluetooth.swift`, `DropNearShare.swift` | mac/iOS-only | needs the veylit stack on both ends; Windows uses drag-in |
| Drop wire protocol + server | `DropWire.swift`, `DropServer.swift` | not ported | only meaningful with the Apple clients |
| Activities / live activities | `Activities.swift`, `IPhoneActivities.swift`, `Live.swift` | ported (simplified) | island states are the activity model; no lock-screen mirror |
| Devices / continuity list | `Devices.swift` | mac-only | Handoff; the tray covers local devices |
| Menu bar extras | `App.swift` | swapped | tray icon + menu |
| Design tokens | `Design.swift` | ported | `notch_cards.py` constants |
| Help panel | `Help.swift` | ported | tray → Help (opens `README`) |
| macOS entitlements / signing | `Veylit.entitlements` | irrelevant | exe is unsigned by default; eSign optional |
| AirDrop | system | swapped | drag-in to the drop tile |

## What changes behaviourally

- **Corners are hard-edged.** Tk on Windows has no per-pixel alpha, so the island
  is a colour-keyed window. Rounded corners are drawn; the outline is not
  anti-aliased against the desktop.
- **No spring physics.** Slide is a fixed 220 ms eased tween. It reads fine and
  costs nothing.
- **Peek is time-limited, not gesture-limited.** No notch hover tracking on
  Windows, so peek auto-opens or auto-hides on a timer.
- **Tray replaces the menu bar.** Same actions, different place.

## Not in scope, on purpose

Multi-device drop, iPhone companion mirroring, and per-app audio routing all need
Apple machinery on both ends. Everything else in the veylit tree has a row above.
