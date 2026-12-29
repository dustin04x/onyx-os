# Records docs/screenshots/onyx-boot.gif and onyx-boot.png from a live build and
# real QEMU serial boot. Run from the repository root:
#   env -u NO_COLOR COLORTERM=truecolor vhs docs/recordings/boot.tape
Output docs/screenshots/onyx-boot.gif
Set Shell "fish"
Set Theme "TokyoNightStorm"
Set FontFamily "FiraCode Nerd Font"
Set FontSize 12
Set Width 1400
Set Height 860
Set Padding 16
Set WindowBar "Colorful"
Set BorderRadius 10
Set Framerate 24
Set PlaybackSpeed 2.5
Set TypingSpeed 20ms

Hide
Type "function fish_prompt; set_color --bold cyan; echo -n 'onyx'; set_color normal; echo -n ' '; set_color brblue; echo -n (prompt_pwd); set_color normal; echo; echo -n '> '; end"
Enter
Sleep 300ms
Show

Type "make clean && make iso"
Enter
Sleep 3s
Type "make run-serial"
Enter
Sleep 9s
Screenshot docs/screenshots/onyx-boot.png
Sleep 1s
