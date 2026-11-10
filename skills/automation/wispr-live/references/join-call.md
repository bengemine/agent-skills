# Join a Teams call

For when the user explicitly asks you to join a Teams call on their account. Wispr Flow starts recording by itself once the app is in the call. The Wispr Flow MCP tools cannot join a call.

Below, `ui` means `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w scripts/teams_ui.ps1)"` with the arguments given.

1. Run `ui -Action restore`, then `ui -Action open -Name "<group chat name>"`, then wait 3 seconds. Done when `ui -Action dump` lists a window titled `Chat | <group chat name> |`.
2. Run `ui -Action press -Name "Join"`. If it prints `NOT_FOUND`, then run `ui -Action meetnow -Name "<group chat name>"`. In a chat with a call running, Meet now joins that call. Done when `dump` lists a window whose title starts with `Meeting`. If a pre-join screen shows `Join now`, turn the mic and camera off, then press `Join now`.
3. Mute at once. If `dump` lists `Mute mic`, the mic is on, so run `ui -Action press -Name "Mute mic"`. Done when `dump` lists `Unmute mic` and `Turn camera on`.
4. Confirm it is the running call: `View and add participants, N participants` should show more than just you.
5. Run `wispr_live.py find`. Done when it shows `"live": true` with a start time from the last minute. If lines stay empty, then Teams may have joined with speakers muted: press `Unmute`, not `Unmute mic`.

## The 60-minute limit

Teams ends a call at 60 minutes and someone starts a new one. Watch for a new `Meeting` window or a new meeting from `find`. If the app is not in the new call, then join again from step 2. If the mic is on in a call you did not join yourself, then tell the user and leave it, because they may be speaking.
