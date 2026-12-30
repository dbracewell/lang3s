status: approved
approved_by: David Bracewell
approved_hash: 68c15a841d45125c13b6d25ab6377e8d5264cd172cf336f34b6c3162a0c8e753

# 192-upgrade-with-backup Upgrade with a backup first
Depends on: 191-install-script

## User story
As an operator, I want to upgrade by running the installer again so that I get the latest version without risking my data.

## Context
Migrations run automatically on start and are not reversed. Going back to an older version means restoring a backup.

## Acceptance criteria
- [ ] Running the installer in an existing install shows the current and new versions, then upgrades. Secrets, addresses and LLM settings are kept.
- [ ] Before the new version starts, it stops the services that write data, then backs up Postgres, the auth database and the secrets into a dated folder private to the installing user.
- [ ] If the backup fails or there is not enough disk space for it, the upgrade stops and the old version is started again.
- [ ] New images are downloaded before anything is stopped, so a failed download leaves the app running.
- [ ] If the new version does not become healthy, the script exits 1, keeps the backup, and prints the commands that restore the previous version.
- [ ] A documented restore command brings back the previous version with its data. A test upgrades, restores and finds the original rows and users.
- [ ] Choosing a version older than the installed one is refused, with a pointer to the restore command.
- [ ] If the latest version is already installed, it says so and changes nothing.
- [ ] Old backups are never deleted by the script, and it prints the backup's location and size.

## Out of scope
- Automatic or scheduled upgrades.
- Upgrades without downtime.
- Backing up models and analytics files. Models can be copied again, and analytics can be rebuilt from Postgres.
