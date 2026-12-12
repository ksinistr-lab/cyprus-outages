#!/usr/bin/env python3
"""
Cyprus Power Outages Analyzer

Analyzes power outage data collected from the Cyprus Electricity Authority (EAC)
website using git scraping methodology.

Author: AI Assistant
License: MIT
"""

import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta


def load_current_data():
    """Load current outage data from outages.json"""
    try:
        with open('outages.json', 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        print("Error: outages.json not found. Run the workflow first.")
        sys.exit(1)
    except json.JSONDecodeError:
        print("Error: outages.json is not valid JSON")
        sys.exit(1)


def get_commit_history():
    """Get list of all commits affecting outages.json"""
    try:
        result = subprocess.run(
            ['git', 'log', '--oneline', '--format=%H|%s', '--', 'outages.json'],
            capture_output=True,
            text=True,
            check=True
        )
        commits = []
        for line in result.stdout.strip().split('\n'):
            if line:
                hash_, message = line.split('|', 1)
                commits.append({'hash': hash_, 'message': message})
        return commits
    except subprocess.CalledProcessError as e:
        print(f"Error getting commit history: {e}")
        return []


def extract_commit_count(message):
    """Extract number of outages from commit message"""
    match = re.search(r'(\d+)\s+active', message)
    if match:
        return int(match.group(1))
    return 0


def analyze_current_outages(data):
    """Analyze current outage statistics"""
    if not data:
        print("No outage data available")
        return

    print("\n" + "=" * 60)
    print("CURRENT OUTAGE ANALYSIS")
    print("=" * 60)

    # Total count
    total = len(data)
    print(f"\nTotal Active Outages: {total}")

    # By category
    categories = Counter(item.get('category', 'Unknown') for item in data)
    print("\nBy Category:")
    for category, count in categories.most_common():
        print(f"  {category}: {count}")

    # By province (English)
    provinces = Counter(item.get('provinceEn', 'Unknown') for item in data)
    print("\nBy Province:")
    for province, count in provinces.most_common():
        print(f"  {province}: {count}")

    # By expected recovery time (grouped by hour)
    recovery_hours = Counter()
    for item in data:
        recovery = item.get('expectedRecoveryTime', '')
        if recovery:
            # Extract hour from format like "12/12/2026 12:00 pm"
            try:
                dt = datetime.strptime(recovery, '%m/%d/%Y %I:%M %p')
                recovery_hours[dt.strftime('%H:00')] += 1
            except:
                pass

    print("\nBy Expected Recovery Hour:")
    for hour, count in sorted(recovery_hours.items()):
        print(f"  {hour}: {count}")

    # Top affected villages
    villages = Counter(item.get('villageEn', 'Unknown') for item in data)
    print("\nTop 5 Affected Villages:")
    for village, count in villages.most_common(5):
        print(f"  {village}: {count}")

    # Recovery time analysis
    print("\nRecovery Time Analysis:")
    for item in data[:5]:  # Show first 5 as sample
        print(f"  - {item.get('villageEn', 'Unknown')} ({item.get('provinceEn', '')}): "
              f"Expected recovery: {item.get('expectedRecoveryTime', 'N/A')}")


def analyze_history():
    """Analyze outage history from git commits"""
    commits = get_commit_history()

    if not commits:
        print("\nNo commit history found")
        return

    print("\n" + "=" * 60)
    print("HISTORY ANALYSIS")
    print("=" * 60)

    print(f"\nTotal Commits: {len(commits)}")

    # Collect outage counts over time
    history = []
    for commit in commits[:20]:  # Last 20 commits
        count = extract_commit_count(commit['message'])
        history.append({
            'hash': commit['hash'],
            'message': commit['message'],
            'count': count
        })

    print("\nRecent Commits (Last 20):")
    for i, entry in enumerate(reversed(history)):
        print(f"  {entry['hash'][:8]}: {entry['message']}")

    # Statistics
    if history:
        counts = [e['count'] for e in history if e['count'] > 0]
        if counts:
            print(f"\nOutage Count Statistics:")
            print(f"  Average: {sum(counts) / len(counts):.1f}")
            print(f"  Min: {min(counts)}")
            print(f"  Max: {max(counts)}")


def generate_report():
    """Generate a comprehensive report"""
    data = load_current_data()
    analyze_current_outages(data)
    analyze_history()

    # Save report
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    report_file = f"report_{timestamp}.md"

    with open(report_file, 'w', encoding='utf-8') as f:
        f.write("# Cyprus Power Outages Report\n\n")
        f.write(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}\n\n")

        total = len(data)
        f.write(f"## Summary\n\n")
        f.write(f"Total Active Outages: {total}\n\n")

        # Categories
        f.write("## By Category\n\n")
        for category, count in Counter(item.get('category', 'Unknown') for item in data).most_common():
            f.write(f"- **{category}**: {count}\n")

        # Provinces
        f.write("\n## By Province\n\n")
        for province, count in Counter(item.get('provinceEn', 'Unknown') for item in data).most_common():
            f.write(f"- **{province}**: {count}\n")

    print(f"\nReport saved to: {report_file}")


if __name__ == '__main__':
    import re

    if len(sys.argv) > 1 and sys.argv[1] == '--report':
        generate_report()
    else:
        data = load_current_data()
        analyze_current_outages(data)
        print("\nRun with --report flag to generate detailed markdown report")
