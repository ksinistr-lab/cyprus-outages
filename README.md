# Cyprus Power Outages Monitor

> Real-time monitoring of power outages in Cyprus using Git Scraping methodology

[![Scrape Power Outages](https://github.com/ksinistr-lab/cyprus-outages/actions/workflows/scrape.yml/badge.svg)](https://github.com/ksinistr-lab/cyprus-outages/actions/workflows/scrape.yml)

## Overview

This project automatically monitors and tracks power outages across Cyprus by scraping data from the [Cyprus Electricity Authority (EAC)](https://www.eac.com.cy/en/distribution/faults/) website. It uses the **Git Scraping** technique pioneered by [Simon Wilson](https://simonwillison.net/2020/Oct/9/git-scraping/).

## How It Works

1. **Every 30 minutes**, GitHub Actions fetches current outage data from EAC
2. **Saves the data** as `outages.json` in the repository
3. **Commits changes** to Git history if data has changed
4. **Git history** becomes a time-series database of outage information

### Why Git Scraping?

- ✅ **Free** - GitHub Actions has generous limits for public repositories
- ✅ **Simple** - Everything in one YAML workflow file
- ✅ **Historical** - Every commit = a snapshot in time
- ✅ **Queryable** - Use `git show` to see historical states
- ✅ **Transparent** - All data is publicly available

## Data Source

**Website**: [EAC Outages Page](https://www.eac.com.cy/en/distribution/faults/)

**Organization**: Cyprus Electricity Authority (EAC)

**Coverage**: All 5 districts of Cyprus
- Lefkosia (Nicosia)
- Lemesos (Limassol)
- Larnaka (Larnaca)
- Pafos (Paphos)
- Ammochostos (Famagusta)

## Repository Structure

```
.
├── .github/
│   └── workflows/
│       └── scrape.yml      # GitHub Actions workflow
├── outages.json           # Current outage data (auto-generated)
├── analyze.py             # Analysis script
├── README.md              # This file
└── LICENSE                # MIT License
```

## Usage

### View Current Outages

```bash
# Clone the repository
git clone https://github.com/ksinistr-lab/cyprus-outages.git
cd cyprus-outages

# View current data
cat outages.json | jq '.'
```

### Analyze Outages

```bash
# Run analysis
python3 analyze.py

# Generate detailed report
python3 analyze.py --report
```

### Query Git History

```bash
# View all commits
git log --oneline outages.json

# See outage count from a specific commit
git show <commit-hash>:outages.json | jq length

# Compare two points in time
git show commit1:outages.json > before.json
git show commit2:outages.json > after.json
```

### Analyze by Province

```bash
# Count outages by province
jq 'group_by(.provinceEn) | map({province: .[0].provinceEn, count: length}) | sort_by(-.count)' outages.json

# Count by district (village)
jq 'group_by(.villageEn) | map({village: .[0].villageEn, count: length}) | sort_by(-.count) | .[:10]' outages.json
```

## Data Format

Each outage record contains:

| Field | Description |
|-------|-------------|
| `status` | Status (e.g., "Active") |
| `category` | "Fault" or "Scheduled Interruption" |
| `provinceEn` | Province name in English |
| `villageEn` | Village name in English |
| `expectedRecoveryTime` | Expected restoration time |
| `startingDateTime` | When the outage started |

Example:
```json
{
  "status": "Active",
  "category": "Fault",
  "provinceEn": "Lefkosia",
  "villageEn": "Nicosia Center",
  "expectedRecoveryTime": "12/12/2026 18:30",
  "startingDateTime": "12/12/2026 14:00"
}
```

## Workflow Schedule

- **Frequency**: Every 30 minutes (:00, :30)
- **Why not on the hour**: Following Simon Wilson's "polite scraping" etiquette
- **Monthly action minutes**: ~1,440 minutes (65% of free tier limit)

## Extending the Project

### Option 1: Email Notifications

Add to `.github/workflows/scrape.yml`:

```yaml
- name: Send notification
  run: |
    count=$(jq length outages.json)
    if [ $count -gt 10 ]; then
      curl -X POST https://api.sendgrid.com/v3/mail/send \
        -H "Authorization: Bearer $SENDGRID_API_KEY" \
        -H "Content-Type: application/json" \
        -d "{\"personalizations\":[{\"to\":[{\"email\":\"you@example.com\"}]}],\"from\":\"...\",\"subject\":\"Power Outages\"}"
    fi
```

### Option 2: CSV Export

Add to workflow:

```yaml
- name: Export CSV
  run: |
    python3 -c "
import json
import csv

with open('outages.json') as f:
    data = json.load(f)

with open('outages.csv', 'w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=data[0].keys())
    writer.writeheader()
    writer.writerows(data)
"
```

### Option 3: Datasette Dashboard

```bash
pip install datasette
datasette outages.json --port 8001
```

### Option 4: Telegram Bot

```python
import requests

def send_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, json={
        'chat_id': CHAT_ID,
        'text': message
    })

# Send alert if outages > threshold
count = len(data)
if count > 15:
    send_telegram(f"⚡ Cyprus Alert: {count} active power outages!")
```

## Important Notes

1. **Ethics**: Follow scraping etiquette - avoid peak hours, be polite
2. **Legality**: All data is public, no authentication required
3. **Reliability**: Site may be unavailable - add error handling
4. **License**: EAC data belongs to them, code is MIT licensed

## Related Resources

- [Git Scraping Method by Simon Wilson](https://simonwillison.net/2020/Oct/9/git-scraping/)
- [Git Scraping GitHub Topics](https://github.com/topics/git-scraping)
- [EAC Outages Page](https://www.eac.com.cy/en/distribution/faults/)
- [git-history Tool](https://github.com/simonw/git-history)
- [Datasette](https://datasette.io/)

## Contributing

Contributions welcome! Feel free to:
- Add new analysis features
- Create visualization dashboards
- Add notification channels
- Improve error handling

## License

This project is licensed under the MIT License - see the LICENSE file for details.

**Note**: The data collected belongs to the Cyprus Electricity Authority (EAC). This project is for educational and informational purposes only.

## Acknowledgments

- [Simon Wilson](https://simonwillison.net/) for the Git Scraping methodology
- [Cyprus Electricity Authority](https://www.eac.com.cy/) for providing public outage data
- [GitHub Actions](https://github.com/features/actions) for the free hosting infrastructure

---

**Built with ❤️ for Cyprus**


