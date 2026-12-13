# KREUU

> **`kreuu-live/` is the KREUU that's live today** on Discord and Telegram (website, bots, AI engine, admin page). It runs on its own: see `kreuu-live/README.md` and `kreuu-live/ADMIN.md`. To deploy it from this repo, set the hosting service's root directory to `kreuu-live`.
>
> Organisations, multiple workspaces and paid plans are planned for later, paid versions of KREUU. Their pages were taken out of Get started and Sign up; the code is in this repo's history (commit `7541ae2`) if the team needs it.

An AI-powered collaborative communication platform that brings people and AI assistants together in shared conversations.


# KREUU – Backend Setup & GitHub Collaboration Guide

Welcome to the KREUU development team!

This document explains how to set up the KREUU backend, connect your computer to GitHub, configure your local database, and collaborate with other developers.

**Important:** Every developer must have their own local PostgreSQL database. You do not need another developer's database password or database records.

We will also use a branch-based GitHub workflow. Nobody should push directly to the `main` branch.

---

# PART 1: BACKEND DEVELOPMENT SETUP

## 1. Required Software

Before starting, download and install the following software.

| Software | Download |
|---|---|
| Python | https://www.python.org/downloads/ |
| Git | https://git-scm.com/downloads |
| Docker Desktop | https://www.docker.com/products/docker-desktop/ |
| VS Code | https://code.visualstudio.com/ |

### Installation instructions

**Python**
- Download and install Python.
- On Windows, enable "Add Python to PATH" during installation.
- Verify installation:

```bash
python --version
```

**Git**
- Download and install Git.
- Verify installation:

```bash
git --version
```

**Docker Desktop**
- Download and install Docker Desktop.
- Windows users may need WSL 2.
- Open Docker Desktop and wait until it shows that Docker is running.
- Verify installation:

```bash
docker --version
```

**VS Code**
- Download and install Visual Studio Code.
- This will be your main code editor.

## 2. GitHub Account and Repository Access

Before downloading the project, you must have a GitHub account.

Visit:

https://github.com/

### If you are a team member

1. Send your GitHub username to the repository owner.
2. The repository owner will invite you as a collaborator.
3. Open your GitHub notifications or check your email.
4. Accept the repository invitation.
5. Open the KREUU repository and confirm that you can access it.

**Important:** You must accept the invitation before attempting to work on the repository.

### If you are the repository owner

1. Open your KREUU repository on GitHub.
2. Click the `Settings` tab.
3. Find `Collaborators` or `Collaborators and teams` under Access.
4. Click `Add people`.
5. Enter the developer's GitHub username.
6. Send the invitation.
7. Ask the developer to accept it.

Give team members only the permissions they need. Avoid granting unnecessary administrative access.

## 3. Clone the KREUU Repository

Once you have access, you need to download the project onto your computer.

### Step 1: Open the KREUU repository

Go to the KREUU repository on GitHub.

### Step 2: Copy the repository URL

1. Click the green `Code` button.
2. Select HTTPS.
3. Copy the repository URL.

It should look similar to:

```text
https://github.com/dyvyneee/KREUU.git
```

### Step 3: Open PowerShell or VS Code Terminal

Navigate to the folder where you want to keep the project.

For example:

```powershell
cd Documents\Mycodespace
```

### Step 4: Clone the repository

Run:

```bash
git clone "https://github.com/dyvyneee/KREUU.git"
```

Replace the URL with the actual repository URL.

### Step 5: Enter the project folder

```bash
cd KREUU
```

You now have a local copy of the KREUU project.

**What does cloning mean?**

Cloning downloads the project from GitHub to your computer. It also automatically connects your local Git repository to the original GitHub repository using a remote called `origin`.

## 4. Understanding Git Remote (Origin)

Before proceeding, understand these three terms:

- **Local repository:** The project on your computer.
- **Remote repository:** The project hosted on GitHub.
- **Origin:** The default name Git gives to your connected GitHub repository.

### Step 1: Check your GitHub connection

Inside your KREUU folder, run:

```bash
git remote -v
```

You should see something similar to:

```text
origin  https://github.com/USERNAME/KREUU.git (fetch)
origin  https://github.com/USERNAME/KREUU.git (push)
```

If you see this, your GitHub connection is working.

### Step 2: What if nothing appears?

If `git remote -v` returns nothing, you can connect your local repository manually:

```bash
git remote add origin https://github.com/dyvyneee/KREUU.git
```

Then verify:

```bash
git remote -v
```

**Important:** If you cloned the repository using `git clone`, you do not need to add origin again.

### Step 3: Configure your Git identity

Git needs to know who is making commits.

Run these commands, replacing the examples with your own information:

```bash
git config --global user.name "Your Full Name"
git config --global user.email "your-github-email@example.com"
```

Use an email associated with your GitHub account, or your GitHub-provided private `noreply` email.

Verify your configuration:

```bash
git config --global --list
```

This identity appears in your Git commit history. It is not your GitHub password.

## 5. Configure Environment Variables

You need two environment files.

Each developer must create their own files.

Never share your actual passwords or upload `.env` files to GitHub.

### A. Root environment file

Inside the main KREUU folder, create a file named:

```text
.env
```

Add:

```ini
POSTGRES_PASSWORD=your_own_secure_password
```

### B. Backend environment file

Inside the backend folder, create another file named:

```text
.env
```

Add:

```ini
APP_NAME=KREUU
DEBUG=True
SECRET_KEY=your_own_secret_key

DB_USER=kreuu_user
DB_PASSWORD=your_own_secure_password
DB_HOST=localhost
DB_PORT=5432
DB_NAME=kreuu_db
```

Replace the example passwords and secret key with your own values.

You can generate a secure secret key using Python:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

**Important:**

- Root `POSTGRES_PASSWORD` and backend `DB_PASSWORD` must match.
- Every developer should generate their own secret key.
- Never upload actual `.env` files.
- If `.env.example` files exist, use them as templates.
- Never put real passwords or API keys in `.env.example`.

## 6. Start PostgreSQL Using Docker

Make sure Docker Desktop is running.

Open your terminal inside the main KREUU folder.

Run:

```bash
docker compose up -d db
```

Docker will automatically download PostgreSQL 17 if necessary and create your local database.

Check the database status:

```bash
docker compose ps
```

Wait until the database status shows `healthy`.

Your local database configuration:

| Setting | Value |
|---|---|
| Host | localhost |
| Port | 5432 |
| Database | kreuu_db |
| Username | kreuu_user |
| Password | Your own password |

Every developer gets their own PostgreSQL container and database volume.

## 7. Set Up the Python Environment

Open a terminal inside the backend folder.

```bash
cd backend
```

Create your virtual environment:

```bash
python -m venv .venv
```

Activate it on Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

On macOS/Linux:

```bash
source .venv/bin/activate
```

Install the project dependencies:

```bash
pip install -r requirements.txt -r requirements-auth.txt -r requirements-worker.txt
```

**Important:** Always activate your virtual environment before running backend commands.

If you see `(.venv)` at the beginning of your terminal line, your virtual environment is active.

## 8. Start the Backend

Make sure:

- Docker Desktop is running.
- PostgreSQL is healthy.
- Redis is available at the configured `REDIS_URL`.
- Your virtual environment is activated.
- You are inside the backend directory.

Apply the database migrations before starting the API:

```bash
alembic upgrade head
```

For local development, start Redis in a separate terminal from the repository root:

```powershell
docker run --rm --name kreuu-redis -p 127.0.0.1:6379:6379 redis:7
```

Start a Celery worker in another terminal from the backend directory:

```powershell
.\.venv\Scripts\celery.exe -A app.services.celery_app:celery_app worker --loglevel=INFO --pool=solo
```

`app.services.tasks.ping_task` is a queue smoke task; application code can enqueue it with `ping_task.delay()`.
Use `app.services.cache` for JSON cache reads/writes/deletes, and
`app.services.conversation_state` for conversation-scoped JSON state. Conversation state
expires after one hour by default; pass `ttl_seconds` to `set_conversation_state` to
override it. For background persistence, enqueue
`store_conversation_state_task.delay(conversation_id, state, ttl_seconds=3600)`.

Run:

```bash
uvicorn app.main:app --reload
```

Your backend should now be available at:

http://127.0.0.1:8000

### Test the API

| Service | URL |
|---|---|
| API documentation | http://127.0.0.1:8000/docs |
| Home endpoint | http://127.0.0.1:8000/ |
| Health check | http://127.0.0.1:8000/health |

If the backend fails to start, check your terminal for errors and confirm your environment variables and database connection.

---

# PART 2: GITHUB COLLABORATION – STEP-BY-STEP

**EVERY TEAM MEMBER MUST READ AND FOLLOW THIS SECTION.**

This section explains exactly how we will work together on GitHub.

We will use a professional Git workflow called **Feature Branch Workflow**.

Our main rule is simple:

**Nobody should make changes directly to the `main` branch. Every developer must create a separate branch and submit a Pull Request before their changes can enter `main`.**

## 9. Understanding Our GitHub Structure

Think of `main` as the official version of KREUU.

It contains the approved project code.

Developers will create separate branches to work on assigned tasks without affecting the official project.

Example:

```text
KREUU
│
├── main
│
├── feature/user-authentication
│
├── feature/chat-system
│
├── feature/ai-integration
│
├── fix/database-connection
│
└── docs/backend-setup
```

### What are these branches?

| Branch | Purpose |
|---|---|
| `main` | Official project code |
| `feature/...` | Building new features |
| `fix/...` | Fixing bugs |
| `docs/...` | Updating documentation |
| `refactor/...` | Improving existing code |
| `test/...` | Adding or updating tests |

**Never use the main branch for your personal development work.**

## 10. Before Starting a New Task

Imagine the team leader assigns you the task:

"Create the user registration endpoint."

Follow these steps.

### Step 1: Open your KREUU project folder

Open PowerShell or VS Code Terminal.

Make sure you are inside the main KREUU folder, not the backend folder.

### Step 2: Check your current branch

Run:

```bash
git branch
```

The branch with the `*` symbol is your current branch.

### Step 3: Switch to main

```bash
git switch main
```

### Step 4: Download the latest changes

```bash
git pull origin main
```

This ensures you are starting with the latest approved version of KREUU.

### Step 5: Create your own branch

```bash
git switch -c feature/user-registration
```

You have now created a branch called `feature/user-registration` and switched to it.

### Step 6: Verify your branch

```bash
git branch
```

You should see:

```text
  main
* feature/user-registration
```

You are now ready to work.

**Important:** Create a new branch for every new task. Do not use one branch for all your development work.

## 11. Working on Your Assigned Task

Once you have created your branch, you can start coding.

For example, if you are responsible for user registration:

1. Open the backend folder in VS Code.
2. Locate the appropriate files.
3. Create or modify the required code.
4. Test your implementation.
5. Make sure you have not accidentally modified unrelated files.

You can check your changes at any time using:

```bash
git status
```

To see the actual modifications:

```bash
git diff
```

**Important:** All your changes should remain on your own branch.

## 12. Saving Your Changes (Git Commit)

When you finish your task or reach a meaningful development milestone, save your changes.

This is called committing.

### Step 1: Check your changes

```bash
git status
```

### Step 2: Add your changes

```bash
git add .
```

This stages your changes for the next commit.

For more control, you can stage specific files instead:

```bash
git add backend/app/routes/auth.py
```

### Step 3: Commit your changes

```bash
git commit -m "Add user registration endpoint"
```

A commit is a snapshot of your changes.

### Good commit messages

- `Add user registration endpoint`
- `Implement password hashing`
- `Create database connection configuration`
- `Fix authentication validation`
- `Add chat message model`

### Bad commit messages

- `Updated`
- `Done`
- `Changes`
- `My work`
- `Final code`

Always explain what you changed in your commit message.

## 13. Uploading Your Branch to GitHub (Git Push)

After committing your changes, upload your branch to GitHub.

For the first push, run:

```bash
git push -u origin feature/user-registration
```

Replace the branch name with your actual branch name.

For subsequent pushes on the same branch, simply run:

```bash
git push
```

### What just happened?

Your local branch has now been uploaded to GitHub.

However, your changes have NOT entered the official `main` branch.

You still need to create a Pull Request.

**Remember:**

- `git add` stages your changes.
- `git commit` saves your changes locally.
- `git push` uploads your branch to GitHub.
- A Pull Request requests that your changes be reviewed and merged.

## 14. Creating a Pull Request (PR)

A Pull Request is a request asking the repository owner or another authorised developer to review your code before it enters the main project.

Every developer must create a Pull Request after completing an assigned task.

### Step 1: Open GitHub

Visit the KREUU repository on GitHub.

### Step 2: Find your branch

After pushing your branch, GitHub may display a notification:

`Compare & pull request`

Click it.

Alternatively:

1. Open the repository.
2. Click the `Pull requests` tab.
3. Click `New pull request`.
4. Select `main` as the base branch.
5. Select your branch as the compare branch.

Check that the direction is:

```text
base: main  ←  compare: feature/user-registration
```

This means you are requesting to merge your feature branch into main.

### Step 3: Give your Pull Request a title

Examples:

- `Add User Registration API`
- `Implement PostgreSQL Database Connection`
- `Fix Backend Environment Configuration`
- `Add Chat Message Model`

### Step 4: Explain the changes you made

**THIS IS COMPULSORY. NEVER SUBMIT AN EMPTY PULL REQUEST DESCRIPTION.**

Every Pull Request must explain what you implemented, modified or fixed.

Use this template:

```markdown
## Summary
Briefly explain what you implemented or changed.

## Changes Made
- Describe the first change.
- Describe the second change.
- Describe the third change.

## Why Were These Changes Made?
Explain the problem this work solves or the feature it introduces.

## Testing
- [ ] Tested locally.
- [ ] No errors encountered.
- [ ] Existing functionality still works.

## Screenshots (If Applicable)
Attach screenshots or API responses where necessary.
```

### Example of a properly written Pull Request

**Title:**

`Add User Registration API`

**Description:**

```markdown
## Summary
Implemented the user registration endpoint.

## Changes Made
- Created the user registration route.
- Added password hashing.
- Added email validation.
- Connected registration to the database.

## Why Were These Changes Made?
To allow new users to create accounts on KREUU.

## Testing
- [x] Tested locally.
- [x] API tested using Swagger documentation.
- [x] No errors encountered.
```

### Step 5: Submit your Pull Request

Click `Create pull request`.

Your Pull Request is now available for review.

**Important:** Creating a Pull Request does not automatically merge your code into main.

## 15. Reviewing and Merging Pull Requests

This section is especially important for the repository owner and assigned reviewers.

When a developer submits a Pull Request:

1. Open the `Pull requests` tab.
2. Select the Pull Request you want to review.
3. Read the developer's description.
4. Click the `Files changed` tab.
5. Inspect the code modifications.
6. Check for security problems, unnecessary changes and errors.
7. Ask questions or leave comments if something is unclear.
8. Test the code where necessary.

After reviewing, you can:

- **Approve:** The changes are acceptable.
- **Request changes:** The developer must correct something.
- **Comment:** Ask questions or provide feedback.

Once approved and all required checks pass, an authorised reviewer can merge the Pull Request.

### If changes are requested

The developer should:

1. Return to VS Code.
2. Make the requested corrections on the same branch.
3. Test the changes.
4. Commit the corrections.

For example:

```bash
git add .
git commit -m "Fix registration validation"
git push
```

The existing Pull Request automatically updates.

You do not need to create another Pull Request for the same task.

**Important:** Never merge code you have not reviewed or tested.

## 16. Updating Your Branch When Other Developers Merge Changes

Imagine you are working on `feature/chat-system`.

Meanwhile, another developer completes their task and merges changes into `main`.

Your branch may now be behind the latest main branch.

You should update your branch before continuing or submitting your Pull Request.

### Step 1: Save your current work

Make sure your changes are committed.

Check:

```bash
git status
```

If you have unfinished changes, commit them or safely stash them before switching branches.

### Step 2: Get the latest GitHub updates

```bash
git fetch origin
```

### Step 3: Switch to main

```bash
git switch main
```

### Step 4: Update main

```bash
git pull origin main
```

### Step 5: Return to your working branch

```bash
git switch feature/chat-system
```

### Step 6: Merge the latest main into your branch

```bash
git merge main
```

Your branch now includes the latest changes from main.

### What if there are merge conflicts?

A merge conflict happens when Git cannot automatically combine changes, usually because two developers modified overlapping parts of the same file.

Do not panic.

1. Open the affected files in VS Code.
2. Find the sections marked as conflicts.
3. Review both versions.
4. Decide what the final code should contain.
5. Save the corrected file.

Then run:

```bash
git add .
git commit -m "Resolve merge conflicts with main"
git push
```

If Git has already created a merge commit automatically after conflict resolution, do not create another commit unnecessarily. Check `git status` first.

**Important:** Never blindly delete another developer's code to resolve a conflict. Ask the team leader or the developer responsible for that code if you are unsure.

## 17. What to Do After Your Pull Request Is Merged

Once your Pull Request has been successfully merged:

1. Return to your terminal.
2. Switch to main.
3. Download the latest changes.

```bash
git switch main
git pull origin main
```

4. Delete your completed local branch:

```bash
git branch -d feature/user-registration
```

5. Delete the remote branch if it has not already been deleted:

```bash
git push origin --delete feature/user-registration
```

Replace the branch name with your completed branch.

You can now create a new branch for your next task.

**Never delete a branch that still contains unmerged work.**

## 18. Important Git Commands Reference

| Command | What it does |
|---|---|
| `git status` | Shows your current changes |
| `git branch` | Lists local branches |
| `git switch main` | Switches to main |
| `git switch -c feature/name` | Creates and switches to a branch |
| `git remote -v` | Shows your connected GitHub repository |
| `git fetch origin` | Gets information about remote changes |
| `git pull origin main` | Updates your local main branch |
| `git add .` | Stages your changes |
| `git commit -m "message"` | Saves your changes locally |
| `git push -u origin branch-name` | Uploads a new branch |
| `git push` | Uploads subsequent changes |
| `git merge main` | Merges main into your current branch |
| `git log --oneline` | Shows recent commits |
| `git branch -d branch-name` | Deletes a merged local branch |

---

# PART 3: REPOSITORY SECURITY AND TEAM RULES

## 19. Protecting the Main Branch

The repository owner must configure branch protection.

Go to:

**GitHub Repository → Settings → Branches → Add branch protection rule**

Set the branch name pattern to:

```text
main
```

Enable the available options:

1. Require a pull request before merging.
2. Require at least one approval before merging.
3. Require conversation resolution before merging.
4. Block force pushes.
5. Prevent branch deletion where supported.

If automated checks are configured, require them to pass before merging.

This protects the official project from accidental changes.

The repository owner must also follow the same Pull Request workflow.

## 20. Files That Must Never Be Uploaded to GitHub

Never upload:

- `.env` files.
- Database passwords.
- API keys.
- Secret keys.
- Personal credentials.
- Private certificates.
- Local database backups containing private data.
- Python virtual environments.

Make sure the project's `.gitignore` contains entries similar to:

```gitignore
# Environment variables
.env
.env.*
!.env.example

# Python
__pycache__/
*.py[cod]
.venv/
venv/

# Database
*.sqlite3
*.db

# System
.DS_Store
Thumbs.db
```

Keep safe example configuration files such as `.env.example` in GitHub.

**Security warning:** If you accidentally upload a password, API key or secret to GitHub, inform the repository owner immediately and rotate the exposed credential. Deleting the file in a later commit does not remove it from Git history.

## 21. Database Collaboration Rules

1. Every developer must use their own local database.
2. Never share database passwords.
3. Coordinate changes to database models and schemas with the backend team.
4. When changing database models, include the appropriate migration files in your Pull Request if the project uses database migrations.
5. Never delete database volumes without backing up important data.
6. Never commit local database files or private database backups.

## 22. Useful Docker Commands

Start PostgreSQL:

```bash
docker compose up -d db
```

Check running containers:

```bash
docker compose ps
```

View PostgreSQL logs:

```bash
docker compose logs db
```

Stop PostgreSQL:

```bash
docker compose stop db
```

Start PostgreSQL again:

```bash
docker compose start db
```

Stop and remove containers:

```bash
docker compose down
```

**Warning:** Do not run `docker compose down -v` unless you intentionally want to delete your local database data.

---

# PART 4: THE COMPLETE TEAM WORKFLOW

Every developer must follow this process whenever they receive a new task.

### Before development

```bash
git switch main
git pull origin main
git switch -c feature/your-task-name
```

### During development

```bash
git status
git diff
```

Write your code and test it.

### Save your changes

```bash
git add .
git commit -m "Describe your changes"
```

### Upload your branch

```bash
git push -u origin feature/your-task-name
```

### On GitHub

1. Open the KREUU repository.
2. Create a Pull Request.
3. Select `main` as the base branch.
4. Select your feature branch as the compare branch.
5. Write a clear description of all changes.
6. Submit the Pull Request.
7. Wait for code review and approval.
8. Merge only after approval and required checks.

### After merging

```bash
git switch main
git pull origin main
```

Delete your completed branch and start the next task.

---

# FINAL TEAM RULES

1. Never develop directly on `main`.
2. Never push directly to `main`.
3. Always create a new branch for a new task.
4. Always pull the latest changes before starting a task.
5. Always test your code before creating a Pull Request.
6. Always explain your changes in your Pull Request description.
7. Always review other developers' code respectfully.
8. Never upload passwords, API keys or `.env` files.
9. Never force-push shared branches.
10. Never delete another developer's branch without permission.
11. Always communicate before making major database or architectural changes.
12. Ask questions whenever you do not understand a Git command or development process.

---

# WELCOME TO KREUU!

We are building an AI-powered collaborative communication platform.

Remember, we are not just writing code. We are learning how to build, maintain and collaborate on a professional software engineering project.

**Write clean code. Communicate clearly. Review each other's work. Protect the main branch.**

Let's build something great together!
