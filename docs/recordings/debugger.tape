# Records docs/screenshots/onyx-debugger.gif and onyx-debugger.png from a live
# `make debug` session (QEMU TCG target + real Textual debugger TUI).
# Run from the repository root:
#   env -u NO_COLOR COLORTERM=truecolor vhs docs/recordings/debugger.tape
Output docs/screenshots/onyx-debugger.gif
Set Shell "fish"
Set Theme "TokyoNightStorm"
Set FontFamily "FiraCode Nerd Font"
Set FontSize 14
Set Width 1600
Set Height 1000
Set Padding 12
Set WindowBar "Colorful"
Set BorderRadius 10
Set Framerate 20
Set PlaybackSpeed 0.5
Set TypingSpeed 60ms

Hide
Type "function fish_prompt; set_color --bold cyan; echo -n 'onyx'; set_color normal; echo -n ' '; set_color brblue; echo -n (prompt_pwd); set_color normal; echo; echo -n '> '; end"
Enter
Sleep 300ms
Show

Type "make debug"
Enter
Sleep 5s
Type "m"
Sleep 600ms
Type "workload_loop"
Enter
Sleep 1.5s
Screenshot docs/screenshots/onyx-debugger.png
Sleep 2s
Type "t"
Sleep 1.5s
Type "s"
Sleep 1.5s
Type "s"
Sleep 1.5s
Type "c"
Sleep 1.5s
Type "p"
Sleep 1.5s
Type "q"
Sleep 2s
