/**
 * Google Apps Script: Gmail Saved-Search Alert Parser -> GitHub incoming_listings.json
 *
 * Setup:
 * 1. Go to https://script.google.com and create a new project.
 * 2. Paste this file into Code.gs and save.
 * 3. Open Project Settings (gear icon) -> Script Properties and add:
 *      - GITHUB_TOKEN : Fine-grained GitHub Personal Access Token (Contents: Read & Write)
 *      - GITHUB_OWNER : Your GitHub username or org (e.g., "parveensingh")
 *      - GITHUB_REPO  : Your repository name (e.g., "denso-rental-tracker")
 *      - GITHUB_BRANCH: Optional, defaults to "main"
 * 4. Run `processRentalAlertEmails()` once manually to grant Gmail & URL Fetch permissions.
 * 5. Add a time-driven trigger (Triggers -> Add Trigger) to run every 1–6 hours.
 */

const PROCESSED_LABEL_NAME = 'RentalTracker/Processed';
const TARGET_CITIES = [
  'Southfield',
  'Novi',
  'Northville',
  'Farmington Hills',
  'Farmington',
  'Livonia',
  'Bingham Farms',
  'Beverly Hills',
  'Lathrup Village',
  'Royal Oak',
  'Oak Park',
  'Berkley',
  'Ferndale',
  'West Bloomfield'
];

function processRentalAlertEmails() {
  const props = PropertiesService.getScriptProperties();
  const token = props.getProperty('GITHUB_TOKEN');
  const owner = props.getProperty('GITHUB_OWNER');
  const repo = props.getProperty('GITHUB_REPO');
  const branch = props.getProperty('GITHUB_BRANCH') || 'main';

  if (!token || !owner || !repo) {
    throw new Error('Missing GITHUB_TOKEN, GITHUB_OWNER, or GITHUB_REPO in Script Properties.');
  }

  const label = getOrCreateLabel_(PROCESSED_LABEL_NAME);
  const query = 'is:unread (from:zillow.com OR from:apartments.com OR from:realtor.com) -label:' + PROCESSED_LABEL_NAME;
  const threads = GmailApp.search(query, 0, 20);

  if (threads.length === 0) {
    Logger.log('No unread rental alert emails found.');
    return;
  }

  const newCandidates = [];
  const seenUrls = new Set();

  threads.forEach(thread => {
    const messages = thread.getMessages();
    messages.forEach(msg => {
      if (!msg.isUnread()) return;
      const from = msg.getFrom() || '';
      const subject = msg.getSubject() || '';
      const bodyText = msg.getPlainBody() || '';
      const bodyHtml = msg.getBody() || '';

      const source = detectSource_(from);
      const urls = extractListingUrls_(bodyHtml + '\n' + bodyText);
      const price = extractPrice_(subject + '\n' + bodyText);
      const beds = extractNumber_(subject + '\n' + bodyText, /(\d)\s*(?:bd|bed|br|bedroom)/i, 2);
      const baths = extractFloat_(subject + '\n' + bodyText, /(\d(?:\.\d)?)\s*(?:ba|bath|bathroom)/i, 2);
      const city = detectCity_(subject + '\n' + bodyText);

      urls.forEach(url => {
        const key = url.toLowerCase().replace(/\/+$/, '');
        if (seenUrls.has(key)) return;
        seenUrls.add(key);

        newCandidates.push({
          name: cleanTitle_(subject, city, source),
          address: '',
          city: city,
          area: city,
          type: /condo|townhome/i.test(subject + ' ' + bodyText) ? 'Condo' : 'Apartment',
          rent: price || 1750,
          beds: beds,
          baths: baths,
          url: url,
          source: source + ' Email Alert',
          highlights: 'Parsed from alert email: ' + subject.slice(0, 120)
        });
      });

      msg.markRead();
    });
    thread.addLabel(label);
  });

  if (newCandidates.length === 0) {
    Logger.log('Processed emails, but no matching listing URLs were extracted.');
    return;
  }

  appendToIncomingListingsJson_(owner, repo, branch, token, newCandidates);
  Logger.log('Appended ' + newCandidates.length + ' candidate(s) to incoming_listings.json.');
}

function appendToIncomingListingsJson_(owner, repo, branch, token, newItems) {
  const apiUrl = 'https://api.github.com/repos/' + owner + '/' + repo + '/contents/incoming_listings.json';
  const headers = {
    Authorization: 'Bearer ' + token,
    Accept: 'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28'
  };

  const getResp = UrlFetchApp.fetch(apiUrl + '?ref=' + encodeURIComponent(branch), {
    method: 'get',
    headers: headers,
    muteHttpExceptions: true
  });

  let existing = [];
  let sha = null;
  if (getResp.getResponseCode() === 200) {
    const payload = JSON.parse(getResp.getContentText());
    sha = payload.sha;
    const decoded = Utilities.newBlob(Utilities.base64Decode(payload.content.replace(/\s+/g, ''))).getDataAsString();
    existing = decoded.trim() ? JSON.parse(decoded) : [];
    if (!Array.isArray(existing)) existing = [];
  } else if (getResp.getResponseCode() !== 404) {
    throw new Error('GitHub GET failed (' + getResp.getResponseCode() + '): ' + getResp.getContentText());
  }

  const existingUrls = new Set(existing.map(x => String(x.url || '').toLowerCase().replace(/\/+$/, '')));
  const toAdd = newItems.filter(item => !existingUrls.has(item.url.toLowerCase().replace(/\/+$/, '')));

  if (toAdd.length === 0) {
    Logger.log('All extracted URLs were already queued in incoming_listings.json.');
    return;
  }

  const merged = existing.concat(toAdd);
  const putBody = {
    message: 'chore: queue ' + toAdd.length + ' rental alert listing(s) from Gmail',
    content: Utilities.base64Encode(JSON.stringify(merged, null, 2) + '\n', Utilities.Charset.UTF_8),
    branch: branch
  };
  if (sha) putBody.sha = sha;

  const putResp = UrlFetchApp.fetch(apiUrl, {
    method: 'put',
    contentType: 'application/json',
    headers: headers,
    payload: JSON.stringify(putBody),
    muteHttpExceptions: true
  });

  const code = putResp.getResponseCode();
  if (code < 200 || code >= 300) {
    throw new Error('GitHub PUT failed (' + code + '): ' + putResp.getContentText());
  }
}

function getOrCreateLabel_(name) {
  let label = GmailApp.getUserLabelByName(name);
  if (!label) label = GmailApp.createLabel(name);
  return label;
}

function detectSource_(from) {
  const f = from.toLowerCase();
  if (f.includes('zillow')) return 'Zillow';
  if (f.includes('apartments')) return 'Apartments.com';
  if (f.includes('realtor')) return 'Realtor.com';
  return 'Alert';
}

function extractListingUrls_(text) {
  const regex = /https?:\/\/(?:www\.)?(?:zillow\.com\/(?:homedetails|apartments)\/[^\s"'<>)]+|apartments\.com\/[^\s"'<>)]+\/[a-z0-9]{6,}\/?|realtor\.com\/rentals\/details\/[^\s"'<>)]+)/gi;
  const matches = text.match(regex) || [];
  return Array.from(new Set(matches.map(u => u.split('?')[0].replace(/[.,;]+$/, '')))).slice(0, 10);
}

function extractPrice_(text) {
  const m = text.match(/\$(\d{1},?\d{3})/);
  return m ? parseInt(m[1].replace(/,/g, ''), 10) : null;
}

function extractNumber_(text, regex, fallback) {
  const m = text.match(regex);
  return m ? parseInt(m[1], 10) : fallback;
}

function extractFloat_(text, regex, fallback) {
  const m = text.match(regex);
  return m ? parseFloat(m[1]) : fallback;
}

function detectCity_(text) {
  const lower = text.toLowerCase();
  for (const city of TARGET_CITIES) {
    if (lower.includes(city.toLowerCase())) return city;
  }
  return 'Southfield';
}

function cleanTitle_(subject, city, source) {
  const cleaned = subject.replace(/^(re:|fwd:|new listing[s]?:|alert:)\s*/i, '').trim();
  return cleaned ? cleaned.slice(0, 72) : city + ' Rental (' + source + ')';
}
