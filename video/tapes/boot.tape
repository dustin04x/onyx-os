# Real `make run-serial` capture for the explainer video.
# Run from the repository root after `make iso`:
#   env -u NO_COLOR COLORTERM=truecolor vhs video/tapes/boot.tape
Output video-assets/boot.mp4
Set Shell "fish"
Set Theme "TokyoNightStorm"
Set FontFamily "FiraCode Nerd Font"
Set FontSize 15
Set Width 1600
Set Height 1000
Set Padding 16
Set WindowBar "Colorful"
Set BorderRadius 12
Set Framerate 30
Set PlaybackSpeed 1.0
Set TypingSpeed 35ms

Hide
Type "function fish_prompt; set_color --bold cyan; echo -n 'onyx'; set_color normal; echo -n ' '; set_color brblue; echo -n (prompt_pwd); set_color normal; echo; echo -n '> '; end"
Enter
Sleep 300ms
Show

Type "clear"
Enter
Sleep 700ms
Type "make run-serial"
Enter
Sleep 11s
