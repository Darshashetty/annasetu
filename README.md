<div align="center">
<p align="center">
  <img src="Assets/Banner/AhaarBonton Banner 2.png" alt="Ahaar Bonton Banner" width="100%">
</p>

### A Surplus Food Redistribution Platform

*Connecting Donors, NGOs, and Volunteers to Reduce Food Waste*

<p>
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white">
  &nbsp; 
  <img src="https://img.shields.io/badge/Django-6.0-092E20?logo=django&logoColor=white">
  <!-- <img src="https://img.shields.io/badge/License-MIT-green.svg">
  <img src="https://img.shields.io/badge/Status-Active-brightgreen"> -->
</p>

</div>

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## 📑 Table of Contents

- [About the Project](#-about-the-project)
- [Key Features](#-key-features)
- [How AhaarBonton Works](#️-how-aharbonton-works)
- [NGO Matching](#ngo-matching-and-recommendation-score)
- [Project Structure](#️-project-structure)
- [Tech Stack](#️-tech-stack)
- [Getting Started](#-getting-started)
- [User Roles](#-user-roles)
- [Contributing](#-contributing)

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## 📌 About the Project

**AhaarBonton (আহার বণ্টন)** is a web-based surplus food redistribution platform built specifically for the context of Karnataka, India. Every day, significant amounts of food go to waste at restaurants, weddings, corporate events, and households, while many people struggle to meet their daily nutritional needs.

This platform provides a structured, community-driven solution to that contradiction. Donors can post surplus food listings, NGOs can claim and coordinate pickups, and volunteers can register to assist with deliveries – all through a single, unified platform designed to work within Karnataka's existing social and organizational fabric.

> *"Ahaar" (আহার) means food, and "Bonton" (বণ্টন) means distribution – together, a name that speaks for itself.*

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## ✨ Key Features

- 🥘 **Food Donation Listings** – Donors post surplus food with title, quantity, category, image, and GPS-based pickup location
- 🏢 **Explainable NGO Matching** – NGOs get suitable donations ranked by expiry urgency, match score, distance, capacity, and collection feasibility
- 🚴 **Volunteer Delivery System** – Volunteers accept open delivery jobs and manage pickups/drop-offs from their dashboard
- 👤 **Verified Authentication** – New accounts verify email before login; existing accounts stay active; password reset is available for verified accounts
- 🔐 **Dual OTP Delivery Verification** – Pickup and delivery OTPs expire from their workflow event and can be used once. Local email is held in memory; no SMS provider is configured
- 📍 **GPS Auto-Location** – One-tap location detection auto-fills addresses using the browser's GPS and OpenStreetMap Nominatim
- 🗺️ **Interactive Food Map** – View available donations using approximate pickup areas (Leaflet.js + OpenStreetMap); exact pickup details remain restricted by workflow state
- ⭐ **Trust Score System** – Both Donors and Volunteers build a 0–100 trust score based on successful, on-time deliveries
- 🏆 **Community Leaderboard** – Dual-view leaderboard ranking top Donors & Volunteers by **Activity** (donations/deliveries) or by **Trust Score**
- 📊 **Transparency Dashboard** – A public-facing page with platform counts, delivered-post totals, and recent delivery activity
- ⚖️ **Recorded-Weight Estimates** – Optional recorded kilograms and estimated meals at 0.4 kg per meal; unknown historical weights are excluded and never inferred
- 🖼️ **Image Uploads** – Food and profile photos are validated images capped at 5 MB
- 📶 **Basic Offline Support (PWA)** – Service Worker caches eligible public static assets; personalized pages are not cached
- 🛠️ **Custom Admin Panel** – A dedicated dashboard for monitoring users, food posts, and platform-wide statistics

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## ⚙️ How AhaarBonton Works

AhaarBonton follows a simple, transparent, and verified flow from food surplus to final delivery.

<br>

### 👤 Step 1  –  Donor Posts Food

A donor (restaurant, household, or event organizer) logs in and creates a food post with:
- Food title, description, and quantity (a separate count)
- Optional recorded weight in kilograms, entered only when it has been measured
- Category (Cooked / Raw / Packaged / Bakery)
- Pickup location (auto-filled via GPS)
- Expiry date and time
- Optional food image

The post immediately becomes visible to all registered NGOs on their dashboard.

### 🏢 Step 2  –  NGO Requests Food

NGOs browse available food sorted by **expiry priority** (soonest expiring first).
They can filter by category and see a live expiry countdown on each card.

When an NGO finds suitable food, they send a **collection request** with an optional message to the donor.

### ✅ Step 3  –  Donor Approves the Request

The donor reviews incoming requests and approves or rejects them.

On **approval**, the system automatically:
- Marks the food post as **Claimed**
- Creates a **Delivery record**
- Generates separate six-digit pickup and delivery OTPs. The pickup code is shared with the donor only after a volunteer accepts; the delivery code is not shared until pickup verification succeeds.

Local email notifications use Django's in-memory backend and are not written to
the terminal or sent externally. A production SMTP provider is not configured
by this repository.

### 🚚 Step 4  –  Volunteer Accepts the Delivery

Volunteers browse open delivery jobs and accept one.

Each job shows:
- Pickup area (the exact donor address is disclosed only after assignment)
- Drop-off location (NGO name)
- Food quantity and expiry time

### 🔐 Step 5  –  Pickup Confirmed (OTP 1)

The volunteer visits the donor and collects the food.
The **Donor shares the Pickup OTP** with the volunteer.

The volunteer enters the Pickup OTP in their dashboard:
- ✅ Correct OTP → Pickup confirmed, status updates to **Picked Up**
- ❌ Wrong OTP → Error shown, volunteer must try again
- Pickup OTP expires 24 hours after volunteer assignment; the exact expiry instant is rejected.

Only after a successful pickup, the application attempts an email notification:
*"Food is on the way! Your Delivery OTP: XXXXXX"*

### 🏁 Step 6  –  Delivery Confirmed (OTP 2)

The volunteer arrives at the NGO and hands over the food.
The **NGO shares the Delivery OTP** with the volunteer.

The volunteer enters the Delivery OTP in their dashboard:
- ✅ Correct OTP → Delivery confirmed, status updates to **Delivered**
- ❌ Wrong OTP → Error shown
- Delivery OTP expires 12 hours after successful pickup verification; the exact expiry instant is rejected.

Expired OTPs cannot be reused. No self-service regeneration is provided; contact
an administrator for an authorized recovery decision.

### 🎉 Step 7  –  Completion & Impact

Once delivery is confirmed, the system automatically updates:

| What | Result |
|---|---|
| Food Post Status | `Delivered` |
| Food Request Status | `Completed` |
| Donor & Volunteer Trust Score | `+5 Points` |
| Leaderboard & Transparency Dashboard | Updated With New Delivery |
| Donor Notification | Email Notification Attempted (delivery depends on configured email backend) |

The public impact page reports delivered posts, monthly completed-delivery
trends, and delivered food by category. Recorded weight includes only completed
deliveries for which a donor explicitly entered a weight. Estimated meals use
that delivered weight at 0.4 kg per estimated meal. Historical records without
a weight remain unknown; quantity is not converted into kilograms, and
estimates are not actual meal or serving counts.

## NGO matching and recommendation score

NGOs can save their location, the food categories they accept, the maximum and
preferred donation quantities, their typical pickup preparation time, and
whether they are currently accepting requests. These values are stored in the
private `NGOProfile` record. Existing NGO accounts receive an empty profile
during migration `0010`; they must complete it before receiving
recommendations. Quantity preferences use the same count unit as the donation
quantity and are not interpreted as kilograms.

A donation is eligible only when it is available, unexpired, has a positive
quantity and valid pickup coordinates, and its category is supported. The NGO
must be active, email-verified, accepting donations, and have a complete valid
profile with sufficient capacity. The donation must also be within the
configured maximum distance, and its expiry must leave enough time for the
NGO's stated preparation lead time, estimated travel, and pickup buffer.
Missing or invalid matching data excludes the candidate; it is not treated as
a successful match.

Eligible candidates receive a transparent score from 0 to 100. Each factor is
normalized to 0–1, multiplied by its weight, and summed:

| Factor | Default weight | Factor value |
|---|---:|---|
| Geographic proximity | 30% | `max(0, 1 - distance_km / maximum_distance_km)` |
| Category compatibility | 25% | `1` for an accepted category; unsupported categories are excluded |
| NGO availability and capacity | 20% | `0.5 + 0.5 * (donation_quantity / NGO_capacity)` for eligible NGOs |
| Expiry urgency | 15% | `clamp(1 - remaining_hours / urgency_window_hours, 0, 1)` |
| Quantity compatibility | 10% | `max(0, 1 - abs(donation_quantity - preferred_quantity) / preferred_quantity)` |

In formula form:

```text
score = sum(weight_i * normalized_factor_i)
```

Default weights sum to 100. They can be overridden with the JSON environment
variable `NGO_MATCHING_WEIGHTS`; the setting rejects unknown factors, negative
weights, and totals other than 100. Other validated matching settings are:

| Environment variable | Default | Meaning |
|---|---:|---|
| `NGO_MATCHING_MAX_DISTANCE_KM` | `50` | Maximum eligible pickup distance |
| `NGO_MATCHING_TRAVEL_SPEED_KMH` | `25` | Assumed average speed used only for the pickup-time estimate |
| `NGO_MATCHING_PICKUP_BUFFER_MINUTES` | `15` | Additional pickup/coordination buffer |
| `NGO_MATCHING_EXPIRY_URGENCY_HOURS` | `24` | Window used to scale expiry urgency |

For example, to set all five weights explicitly:

```text
NGO_MATCHING_WEIGHTS={"distance":30,"category":25,"availability_capacity":20,"expiry_urgency":15,"quantity_compatibility":10}
```

The estimated pickup time is the NGO's saved preparation lead time plus
straight-line Haversine distance divided by the configured assumed speed, plus
the pickup buffer. It is not live routing, traffic data, a volunteer
availability check, or a guaranteed collection time. The application does not
currently have reliable volunteer availability/location data, so volunteer
availability is not included in matching.

The NGO dashboard prioritizes eligible donations by soonest expiry, then score
and distance. When a donor sees suitable NGOs for a post, they are ranked by
score and then distance. Both dashboards show match explanations based on
stored profile and donation facts; filters support category, maximum distance,
quantity, and expiry urgency. Submitting a request does not approve it: the
donor retains control of approval or rejection.

The matching engine uses the existing Leaflet/OpenStreetMap map without a paid
map API. Map pins use coordinates rounded to two decimal places. Precise
pickup details remain restricted by the existing approval and delivery
workflow; NGO profile coordinates are not included in the public map. The
recommendation score is a deterministic, explainable rule-based calculation,
not an AI or machine-learning model.

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## 🗂️ Project Structure

AhaarBonton follows a **multi-app Django architecture** — functionality is split across `core`, `users`, `Food`, and `delivery`.

```
Annasetu/
│
├── ahaarbonton/                 # Django project package (config)
│   ├── __init__.py
│   ├── settings.py
│   ├── urls.py
│   ├── asgi.py
│   └── wsgi.py
│
├── core/                         # Shared models, views & core logic
│   ├── admin.py
│   ├── forms.py
│   ├── models.py
│   ├── tests.py
│   ├── urls.py
│   ├── views.py
│   ├── migrations/
│   ├── services/
│   │   ├── matching.py
│   │   └── notification.py
│   └── management/
│       └── commands/
│           └── expire_food.py
│
├── users/                        # Authentication & account app
│   ├── apps.py
│   ├── backends.py
│   ├── forms.py
│   ├── models.py
│
├── Food/                          # Food listing forms and matching service
│   ├── apps.py
│   ├── forms.py
│   ├── models.py
│   └── services/
│       └── matching.py
│
├── delivery/                      # Delivery & logistics app
│   ├── apps.py
│   ├── models.py
│   └── services/
│       └── notification.py
│
├── templates/
│   ├── base.html
│   ├── home.html
│   ├── transparency.html
│   ├── leaderboard.html
│   ├── food_map.html
│   ├── 403.html
│   ├── 404.html
│   ├── auth/
│   │   ├── login.html
│   │   ├── register.html
│   │   ├── profile.html
│   ├── donor/
│   │   ├── dashboard.html
│   │   ├── add_food.html
│   │   ├── edit_food.html
│   │   └── requests.html
│   ├── ngo/
│   │   ├── dashboard.html
│   │   ├── my_requests.html
│   │   └── request_confirm.html
│   ├── volunteer/
│   │   └── dashboard.html
│   ├── admin_panel/
│   │   └── dashboard.html
│
├── static/
│   ├── css/
│   │   └── style.css
│   ├── js/
│   │   ├── main.js
│   │   └── service-worker.js
│   ├── img/
│   └── favicon/
│
├── media/                    # User-uploaded files (food images, profile pics)
├── Assets/                   # README banners & screenshots
│
├── db.sqlite3
├── manage.py
├── requirements.txt
├── .github/workflows/django-checks.yml
├── .gitignore
└── README.md
```

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## 🛠️ Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend Framework | Django 6.0.5 |
| Language | Python 3.13 (locally verified on 3.13.1) |
| Database | SQLite (default); optional environment-configured PostgreSQL |
| Frontend | HTML5, CSS3, JavaScript |
| Maps | OpenStreetMap + Leaflet.js (Free, no API key) |
| Image Handling | Pillow |
| Templating | Django Templates |
| Offline Support | Service Worker (PWA) |

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## 🚀 Getting Started

### Prerequisites

- Python 3.13 (the project runtime; Django 6 requires Python 3.12 or newer)
- pip

### Installation

**1. Clone the repository**
```bash
git clone https://github.com/Darshashetty/annasetu.git
cd annasetu
```

**2. Create and activate a virtual environment**
```bash
# Windows
python -m venv venv
venv\Scripts\activate

# Linux / macOS
python -m venv venv
source venv/bin/activate
```

**3. Install dependencies**
```bash
pip install -r requirements.txt
```

**4. Configure a local-only development environment**

The default database is SQLite. The debug flag is off by default; enable it
explicitly for local development. If no local secret is supplied while debug
mode is on, Django generates an ephemeral key for that process only:

```powershell
# Windows PowerShell
$env:DJANGO_DEBUG = "true"
$env:DJANGO_ALLOWED_HOSTS = "localhost,127.0.0.1"
```

```bash
# Linux / macOS
export DJANGO_DEBUG=true
export DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
```

Do not use the ephemeral development key in a deployed environment. A
non-debug environment must supply `DJANGO_SECRET_KEY` and explicit allowed
hosts through its secret/environment manager. Do not put credentials in this
repository. In debug mode, email messages are held by Django's in-memory
backend. Non-debug email uses SMTP only when `EMAIL_HOST`, `EMAIL_PORT`,
`EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`, and the TLS/SSL
choice are explicitly configured. Credentials are never required for local
checks or tests.

**5. Apply migrations to your local SQLite database**

This command is for a developer's local database only. Do not point it at a
production or shared database without the operator's separate migration
approval and backup/release plan.
```bash
python manage.py migrate
```

**6. Create a superuser (Optional)**
```bash
python manage.py createsuperuser
```

**7. Run the development server**
```bash
python manage.py runserver
```

Now open your browser and visit **http://127.0.0.1:8000** 🎉

New registrations must verify their email before signing in. In local debug
mode, registration emails are kept in Django's in-memory email backend and a
one-time development verification link is shown on the login page after
registration. In a deployed environment, configure SMTP before accepting
registrations; password-reset links are sent only to verified accounts.

### Optional PostgreSQL configuration

SQLite remains the out-of-the-box local database. To use PostgreSQL, supply
either a `DATABASE_URL` using the `postgresql://` scheme or the `DB_ENGINE`,
`POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, and
optional `POSTGRES_PORT` / `POSTGRES_SSLMODE` environment variables. The
application does not connect to a PostgreSQL service unless that configuration
is present. SQLite remains the local debug default; non-debug settings refuse
to start without PostgreSQL configuration. Keep the URL and password in an
environment/secret manager; never commit them. The local CI workflow and
default test configuration use SQLite and do not need PostgreSQL credentials.

### Optional email provider configuration

SMTP delivery is not enabled by the Render Blueprint or local checks. An
operator may set the SMTP environment variables above in the provider's secret
manager after selecting an email provider. The application does not provide an
SMS integration; selecting `method="sms"` without a configured provider fails
explicitly rather than printing or simulating delivery.

### Android app over USB

The repository includes a Capacitor Android app in [`mobile/`](mobile/).
It opens the Django server through the phone's USB connection, so the app can be installed and used
on a physical Android phone while the development server is running.

Prerequisites:

- Android Studio or Android SDK with `adb`
- Node.js and npm
- USB debugging enabled on the Android phone

Start Django so it is available on port `8000`, then run these commands from `mobile/`:

```powershell
npm install
npm run android:build
adb reverse tcp:18000 tcp:8000
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

The `adb reverse` command is required each time the phone is reconnected. It forwards the app's
`http://127.0.0.1:18000` requests to Django's port `8000` on the computer. To install and forward in one step
after building, use `npm run android:install`.

### Render configuration and deployment boundary

[`render.yaml`](render.yaml) is a configuration reference, not a deployment
instruction. Automatic deploys are disabled, and the build command does not
apply migrations. Local CI never deploys or reads provider credentials.

Before any real deployment, the service owner must separately choose and
configure a persistent database, provide the production `DJANGO_SECRET_KEY`
and allowed hosts through the provider's secret manager, decide a reviewed
backup/migration/release procedure, and explicitly approve deployment. No
provider credentials, live database access, production migration, or deployment
is part of local setup or verification. Do not use ephemeral SQLite storage
for persistent service data. The application refuses to start with SQLite when
`DJANGO_DEBUG` is disabled; an operator must provide PostgreSQL configuration
before an explicitly approved deployment.

When deploying behind a trusted reverse proxy, set
`DJANGO_TRUST_PROXY_SSL_HEADER=true` so Django recognizes the proxy's HTTPS
forwarding header and does not redirect secure requests in a loop. The Render
Blueprint enables this only for Render's trusted proxy.

### Local validation

The checked-in GitHub Actions workflow runs Django system checks, the normal
`python manage.py test` suite, and `python manage.py makemigrations --check --dry-run`
with an isolated SQLite configuration and disposable test database. It has no
deploy job and requires no provider secrets. Run the same commands locally
after setting the development environment above.

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>

## 👥 User Roles

| Role | Description |
|------|-------------|
| 👤 **Donor** | Individuals, restaurants, or businesses that post surplus food |
| 🏢 **NGO** | Organizations that claim food donations and manage distribution |
| 🚴 **Volunteer** | Individuals who help with pickup and delivery of food |
| 🛠️ **Admin** | Manages users, monitors food posts, and oversees platform activity |

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%"/>


## 🤝 Contributing

Contributions are welcome! If you'd like to improve the platform:

1. Fork the repository
2. Create a new branch (`git checkout -b feature/your-feature`)
3. Commit your changes (`git commit -m 'Add some feature'`)
4. Push to the branch (`git push origin feature/your-feature`)
5. Open a Pull Request
