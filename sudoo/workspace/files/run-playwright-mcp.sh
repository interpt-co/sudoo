#!/bin/bash
# Playwright MCP wrapper — connects to existing browser on Xvfb display :99 via CDP
export DISPLAY=:99
export PLAYWRIGHT_BROWSERS_PATH=/opt/playwright-browsers
exec playwright-mcp --cdp-endpoint http://localhost:9222 "$@"
