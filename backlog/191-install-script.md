status: approved
approved_by: David Bracewell
approved_hash: e65c9874cd8ef68f21e59528161251018a309c1ef6479bb853cd3cff80fe45a9

# 191-install-script Install Lang3s with one command
Depends on: 190-release-workflow

## User story
As someone with Docker, I want to install Lang3s with one command so that I do not have to write configuration or make up secrets.

## Acceptance criteria
- [ ] The documented command installs the latest release into a `lang3s` folder, starts it, waits until it is healthy and prints the addresses to open. A version and a folder can be chosen.
- [ ] Before changing anything, it checks for Docker, Compose, free disk space and free ports, and names what is missing.
- [ ] Downloaded files are checked against the release checksums. On a mismatch it stops, and nothing is started.
- [ ] It generates a random value for each required secret. The secrets folder is private to the installing user, and the containers can read the files on Linux and macOS.
- [ ] An existing secret is never overwritten or printed. The script says which file holds the admin passphrase.
- [ ] It allows localhost and the machine's detected LAN address. Options add another address or a domain, and a domain turns on HTTPS.
- [ ] An LLM endpoint, model and key are optional. The key is typed at a hidden prompt or read from a file, never passed as an argument.
- [ ] With no terminal attached, it uses the options and defaults and never waits for input.
- [ ] A download cut off partway runs nothing, and the script never uses `sudo` or deletes data.
- [ ] If the app does not become healthy, it exits 1 and says how to see the logs.

## Out of scope
- Installing Docker.
- Windows without WSL.
- Upgrades (192-upgrade-with-backup).
