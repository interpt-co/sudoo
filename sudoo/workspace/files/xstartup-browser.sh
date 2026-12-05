#!/bin/bash
# Chrome on Xvfb for Playwright CDP + screencast
export DISPLAY=:99
export PLAYWRIGHT_BROWSERS_PATH=/opt/playwright-browsers

CHROME=$(find /opt/playwright-browsers -name "chrome" -type f 2>/dev/null | head -1)

# Pre-configure Chrome profile: disable password manager, autofill, translation
CHROME_DIR=/home/odoo/.chrome-kiosk
mkdir -p "$CHROME_DIR/Default"
cat > "$CHROME_DIR/Default/Preferences" << 'PREFS'
{"credentials_enable_service":false,"password_manager":{"saving_enabled":false},"profile":{"password_manager_enabled":false,"default_content_setting_values":{"automatic_downloads":1}},"autofill":{"profile_enabled":false,"credit_card_enabled":false},"translate":{"enabled":false},"translate_blocked_languages":["en","pt"]}
PREFS
touch "$CHROME_DIR/First Run"

# Auto-restart loop: if Chrome crashes, relaunch it
while true; do
    if [ -n "$CHROME" ]; then
        "$CHROME" --no-sandbox --disable-gpu \
            --window-size=1920,1080 --window-position=0,0 \
            --user-data-dir="$CHROME_DIR" \
            --disable-dev-shm-usage --no-first-run --no-default-browser-check \
            --disable-infobars --hide-crash-restore-bubble \
            --disable-session-crashed-bubble --noerrdialogs \
            --password-store=basic \
            --disable-popup-blocking \
            --deny-permission-prompts \
            --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 \
            http://localhost:8069
    fi
    sleep 2
done
