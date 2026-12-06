@echo off
rem Champ Fleet shim: run flutter from the Linux SDK inside WSL (Smart App Control blocks the Windows Flutter SDK).
wsl.exe -d Ubuntu --cd "%CD%" --exec bash -c ". \"$HOME/.champ-fleet-env\"; exec flutter \"$@\"" flutter %*
