---
paths:
  - "ui/**"
  - "electron/**"
  - "android/**"
---

# Screens

Ask the user before any change on a screen (see `CLAUDE.md`). Read `ui/STYLE_GUIDE.md` before you write or change one: always start with the common components and styles.

- **Controls** come from `ui/common/components/`. Never restyle one for a single screen: a new look is a prop or a variant in the component's own stylesheet. New colors, sizes and radii are tokens in `ui/common/styles/theme.css`.
- **Text states facts,** in plain words. No rhetorical questions, no text the user can do nothing with, no tooltips. A warning is a few words that name what is wrong, as in "No matching flats". A step that worked is no warning.
- **Data panels show data.** Actions sit in the action menus that exist.
- **Offline is a status, not an error.** Show a telescope, PHD2 or telescope computer that cannot be reached in a status chip: no error message, no desktop notification, no `ERROR` in the log.
- **Error messages** only when an action of the user fails, or when something that worked breaks during a night. A desktop notification only when the user must act, and never at startup.
- The app makes no browser console errors and no failed requests. `build/tpm/` fails a run on either.

## Who talks to the backend

- `ui/`: only `common/services/backendApi.ts` and `common/utils/socketClient.ts`. Files under `ui/common/` import from no other folder of `ui/`.
- `electron/`: only `backend_client.js`.
- `android/`: the same calls as the desktop. `DesktopTypes.kt` is generated, never edited by hand. `app` holds the screens, `desktop` the connection to the backend, `indi` the direct connection to a telescope. It is for the home network only.
