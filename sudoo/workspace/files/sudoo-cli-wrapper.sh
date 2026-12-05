#!/bin/bash
# Sudoo CLI wrapper — prints branded banner then hands off to Claude CLI

# 24-bit ANSI colors — from mascot SVG palette + Catppuccin Mocha
f_fur='\033[38;2;196;149;96m'
f_ear='\033[38;2;232;184;154m'
f_eye='\033[38;2;26;26;26m'
f_wht='\033[38;2;255;255;255m'
f_nose='\033[38;2;232;136;122m'
f_mouth='\033[38;2;176;120;72m'
f_blush='\033[38;2;232;160;144m'
f_face='\033[38;2;245;232;216m'
f_peach='\033[38;2;250;179;135m'
f_sub='\033[38;2;166;173;200m'
b_fur='\033[48;2;196;149;96m'
b_face='\033[48;2;245;232;216m'
b_wht='\033[48;2;255;255;255m'
b_blush='\033[48;2;232;160;144m'
b_nose='\033[48;2;232;136;122m'
r='\033[0m'
bo='\033[1m'

# Letter color (peach)
L='\033[38;2;250;179;135m'

# Mascot (left, oval) + "sudoo" block text (right)
printf "\n"
printf "    ${f_fur}▄${r}                           ${f_fur}▄${r}\n"
printf "   ${f_fur}▄${f_ear}▄${f_fur}▄${r}      ${f_fur}▄▄▄▄▄▄▄▄▄▄▄${r}      ${f_fur}▄${f_ear}▄${f_fur}▄${r}\n"
printf "  ${b_fur}${f_ear}▄██${r}${b_fur}  ${r}  ${f_fur}▄${b_fur}                 ${r}${f_fur}▄${r}  ${b_fur}  ${f_ear}██▄${r}     ${L}▄▄▄▄${r} ${L}█${r}  ${L}█${r} ${L}█▄▄▄${r} ${L}▄▄▄▄${r} ${L}▄▄▄▄${r}\n"
printf "  ${b_fur}${f_ear} ██${r}${b_fur}  ${r}${f_fur}▄${b_fur}                     ${r}${f_fur}▄${r}${b_fur}  ${f_ear}██ ${r}     ${L}█${r}    ${L}█${r}  ${L}█${r} ${L}█${r}  ${L}█${r} ${L}█${r}  ${L}█${r} ${L}█${r}  ${L}█${r}\n"
printf "  ${b_fur}${f_fur}▀▀▀${r}${b_fur} ${r}${b_fur}   ${f_wht}▄▄▄▄▄▄${r}${b_fur}   ${f_wht}▄▄▄▄▄▄${r}${b_fur}   ${r}${b_fur} ${f_fur}▀▀▀${r}     ${L}▀▄▄▄${r} ${L}█${r}  ${L}█${r} ${L}█${r}  ${L}█${r} ${L}█${r}  ${L}█${r} ${L}█${r}  ${L}█${r}\n"
printf "        ${b_fur}  ${b_wht}${f_eye}▄${f_wht} ▄▄▄${f_eye}▄▄${r}${b_fur} ${b_wht}${f_eye}▄${f_wht} ▄▄▄${f_eye}▄▄${r}${b_fur}  ${r}       ${L}▄▄▄▀${r} ${L}█▄▄▀${r} ${L}█▄▄▀${r} ${L}█▄▄▀${r} ${L}█▄▄▀${r}\n"
printf "        ${b_fur}  ${b_wht}${f_eye}█ ████ █${r}${b_fur} ${b_wht}${f_eye}█ ████ █${r}${b_fur}  ${r}       ${L}▀▀▀▀${r} ${L}▀▀▀▀${r} ${L}▀▀▀▀${r} ${L}▀▀▀▀${r} ${L}▀▀▀▀${r}\n"
printf "        ${b_fur}   ${f_fur}▄${b_wht}${f_eye}▀▀▀▀▀${r}${b_fur}   ${f_fur}▄${b_wht}${f_eye}▀▀▀▀▀${r}${b_fur}   ${r}\n"
printf "         ${b_fur}${f_blush}▄▄${r}${b_fur}${f_face}▄▄▄▄▄${r}${b_fur}${f_nose}▄${r}${b_fur}${f_face}▄▄▄▄▄${r}${b_fur}${f_blush}▄▄${r}${b_fur} ${r}      ${f_sub}Odoo Development Agent${r}\n"
printf "         ${b_fur} ${b_blush}  ${b_face}     ${b_nose} ${b_face}     ${b_blush}  ${r}${b_fur} ${r}\n"
printf "          ${b_fur}${f_face}▄${b_face}      ${f_mouth}╰ w ╯${f_face}      ${b_fur}▄${r}\n"
printf "           ${f_fur}▀${b_fur}${f_face}▀▀▀▀▀▀▀▀▀▀▀▀▀${r}${f_fur}▀${r}\n"
printf "             ${f_fur}▀▀▀▀▀▀▀▀▀▀▀${r}\n"
printf "\n"

exec claude --dangerously-skip-permissions --model "${SUDOO_MODEL:-claude-sonnet-4-5-20250929}" "$@"
