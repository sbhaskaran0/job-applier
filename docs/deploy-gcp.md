# Running the postings refresh on Google Cloud

A Cloud Run **job** runs `python -m src.ingest` once a day and writes to the
hosted database described in [data-model.md](data-model.md). It listens on no
port and has no public address. It can reach public job data only: its database
login has no access to applications or answers, and the image holds no profile.

```mermaid
flowchart LR
    S["Cloud Scheduler<br/>06:00 Pacific"] -->|"starts, as applyer-scheduler"| J["Cloud Run job<br/>applyer-refresh"]
    K["Secret Manager<br/>applyer-ingest-url"] --> J
    B["active boards<br/>in the database"] --> J
    J --> F["fetch every board"] --> P[("sourcing.*")]
    P --> L["each machine syncs<br/>its local copy"]
```

This repo is public. Never commit the project id, the billing account or a
connection string.

## First deployment

Set up the database first (data-model.md). Then, in **Git Bash** from the repo
root, with `gcloud` signed in. Every command names its project.

```sh
export PATH="$PATH:$LOCALAPPDATA/Google/Cloud SDK/google-cloud-sdk/bin"
PROJECT=applyer-xxxxxx            # must be globally unique: pick a random suffix
BILLING=XXXXXX-XXXXXX-XXXXXX
REGION=us-east4

gcloud.cmd projects create $PROJECT --name=applyer
gcloud.cmd billing projects link $PROJECT --billing-account=$BILLING
gcloud.cmd services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com \
  billingbudgets.googleapis.com cloudscheduler.googleapis.com --project=$PROJECT
```

Wait about two minutes: until the new permissions spread, the next commands can
fail with `PERMISSION_DENIED`. Run any that do again.

```sh
gcloud.cmd artifacts repositories create applyer --repository-format=docker \
  --location=$REGION --project=$PROJECT
# An alert, not a limit.
gcloud.cmd billing budgets create --billing-account=$BILLING \
  --display-name=applyer-1usd --budget-amount=1USD \
  --filter-projects=projects/$PROJECT --billing-project=$PROJECT \
  --threshold-rule=percent=0.5 --threshold-rule=percent=0.9 --threshold-rule=percent=1.0
gcloud.cmd iam service-accounts create applyer-run --project=$PROJECT
gcloud.cmd iam service-accounts create applyer-scheduler --project=$PROJECT

# Straight from .env to the secret; nothing is printed.
python -c "import sys; from src import clouddb; sys.stdout.write(clouddb.setting('APPLYER_INGEST_URL'))" \
  | gcloud.cmd secrets create applyer-ingest-url --data-file=- --project=$PROJECT
gcloud.cmd secrets add-iam-policy-binding applyer-ingest-url --project=$PROJECT \
  --member=serviceAccount:applyer-run@$PROJECT.iam.gserviceaccount.com \
  --role=roles/secretmanager.secretAccessor
```

Commit, then build and create the job:

```sh
IMG=$REGION-docker.pkg.dev/$PROJECT/applyer/applyer-ingest:$(date +%Y%m%d-%H%M)
gcloud.cmd builds submit . --config=cloud/cloudbuild.yaml \
  --substitutions=_IMAGE=$IMG --project=$PROJECT
gcloud.cmd run jobs create applyer-refresh --image=$IMG --region=$REGION \
  --project=$PROJECT \
  --service-account=applyer-run@$PROJECT.iam.gserviceaccount.com \
  --set-secrets=APPLYER_INGEST_URL=applyer-ingest-url:latest \
  --set-env-vars=APPLYER_RUN_SOURCE=cloud \
  --cpu=1 --memory=2Gi --tasks=1 --max-retries=1 --task-timeout=30m
gcloud.cmd run jobs add-iam-policy-binding applyer-refresh --region=$REGION \
  --project=$PROJECT --role=roles/run.invoker \
  --member=serviceAccount:applyer-scheduler@$PROJECT.iam.gserviceaccount.com
```

Create the schedule from **PowerShell**. Under Git Bash, `gcloud.cmd` breaks
arguments that contain spaces, and this command then fails without a clear error.

```powershell
$p = "applyer-xxxxxx"
$g = "$env:LOCALAPPDATA\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"
& $g scheduler jobs create http applyer-refresh-daily --location=us-east4 --project=$p `
  --schedule="0 6 * * *" --time-zone="America/Los_Angeles" --http-method=POST `
  --uri="https://run.googleapis.com/v2/projects/$p/locations/us-east4/jobs/applyer-refresh:run" `
  --oauth-service-account-email="applyer-scheduler@$p.iam.gserviceaccount.com"
```

`Python was not found` printed by `gcloud.cmd` is harmless.

To let the web app's **Refresh** button start the job, name it in the gitignored
`.env`. The app uses the `gcloud` login of whoever runs it; no key is stored.

```
APPLYER_CLOUD_JOB=applyer-xxxxxx/us-east4/applyer-refresh
```

## Day to day

```sh
# run now
gcloud.cmd run jobs execute applyer-refresh --region=$REGION --project=$PROJECT
# did it work?
gcloud.cmd run jobs executions list --job=applyer-refresh --region=$REGION --project=$PROJECT
gcloud.cmd logging read resource.type=cloud_run_job --project=$PROJECT --limit=20
# release: commit, build a new tag as above, then
gcloud.cmd run jobs update applyer-refresh --image=$IMG --region=$REGION --project=$PROJECT
# pause or resume the daily run
gcloud.cmd scheduler jobs pause applyer-refresh-daily --location=$REGION --project=$PROJECT
gcloud.cmd scheduler jobs resume applyer-refresh-daily --location=$REGION --project=$PROJECT
```

`python scripts/compare_refreshes.py` shows the last runs side by side, by job
board system and by where they ran.

A run succeeds unless every board failed. It writes everything in one
transaction, so a run that dies changes nothing. Downloading Workday
descriptions stops after 12 minutes; the rest are picked up by later runs.

## Cost

Expected to stay inside the free allowances: 240,000 vCPU-seconds and 450,000
GiB-seconds of Cloud Run a month (a 15-minute daily run uses about 27,000 and
54,000), 3 scheduler jobs and 6 secret versions per billing account, and 0.5 GB
of images. Delete old image tags, keeping the last two.

## Removing it

Set `JOB_APPLIER_DATASTORE=file`, turn the Windows task back on, and pause the
schedule. Deleting the project removes everything on the Google side.
