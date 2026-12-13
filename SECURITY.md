# Security policy

Karmel removes software as root. Report a security problem privately, never in a public issue.

## How to report

Use GitHub's private vulnerability reporting: open the repository's **Security** tab and choose **Report a vulnerability**. Describe what you found, the Ubuntu release and the Karmel version (`apt policy karmel`), and how to reproduce it. You will get an answer as soon as possible, and a fix is released as a new version.

## In scope

- The privileged helper (`karmel-helper`, started through `pkexec`) and everything it does as root.
- The polkit policy and its actions.
- Anything else that runs as root or crosses from the user into root, such as how the helper validates the plan it is sent and drops to the user for work in the home folder.

Bugs that do not cross that boundary (wrong Trust Ratings, display problems) are ordinary bugs: report them in Issues.

## Supported versions

Only the latest release gets fixes.
