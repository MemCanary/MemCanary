# Renders assets/demo.gif: run `vhs assets/demo.tape` from the repository root.
# Needs https://github.com/charmbracelet/vhs. The install line works once the repository is public.
Output assets/demo.gif
Require memcanary

Set FontSize 16
Set Width 1200
Set Height 620
Set TypingSpeed 40ms

Type 'pip install "git+https://github.com/MemCanary/MemCanary"'
Sleep 1s
Ctrl+U
Type "memcanary demo --no-open"
Enter
Sleep 8s
