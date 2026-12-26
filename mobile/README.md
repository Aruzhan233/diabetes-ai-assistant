# DiaDos mobile app

Flutter app for patients and parents (Android, iOS). It covers DIP-28 and the
patient part of DIP-29.

## First run

```bash
cd mobile
./tool/setup.sh     # creates android/ and ios/, gets packages, analyzes, tests
flutter run
```

Commit the generated `android/`, `ios/` and `pubspec.lock`. The backend must be
running (see the main README). The app uses `http://10.0.2.2:8000` on the
Android emulator and `http://localhost:8000` on the iOS simulator. For a real
phone, use the address of your computer in the same Wi-Fi:

```bash
flutter run --dart-define=API_BASE_URL=http://192.168.1.10:8000
```

## Structure

| Folder | Content |
|---|---|
| `lib/domain/` | Units, input checks, classification, trends, models. No Flutter code |
| `lib/core/` | API client, encrypted storage, theme, backend address |
| `lib/state/` | `SessionController` (account, profile, language), `ReadingsController` (readings and offline queue), `LogController` (meals, insulin and other entries, online only) |
| `lib/screens/` | One file per screen |
| `lib/l10n/` | Translations: `app_ru.arb` (template), `app_kk.arb`, `app_en.arb` |

## Rules that must not change by accident

- A value below 3.0 mmol/L opens the emergency screen before saving or sending.
  Personal thresholds do not affect this.
- An implausible value or a possible unit mix-up is never saved silently.
- A reading stays in the queue until the server confirms its `client_uuid`.
- An expired token does not block adding readings.

## Waiting for the backend

- **DIP-23:** there is no token refresh endpoint. After 30 minutes the app asks
  the user to sign in again.
- **DIP-25:** the readings API (`/api/v1/patients/{profile_id}/readings`) is in
  PR #19. Until the backend you run contains it, readings stay in the queue.
- **DIP-26:** the emergency screen always says that the parent has not been
  notified.
- **DIP-32:** the risk card always shows "Not enough data".
- **DIP-24:** an invitation always gives full access, so the patient limits a
  parent after the code has been used. Links have no names, so the app shows
  only the role.
- **DIP-34:** the coach tab is a placeholder without answers.
