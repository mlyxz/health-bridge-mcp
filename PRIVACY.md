# Privacy Policy for HealthMirror

**Effective Date:** 2026-06-12

[简体中文版本 / Chinese version](./PRIVACY.zh.md)

---

## Summary

HealthMirror is a personal-use utility that lets you export your own Apple Health data from your iPhone to your own iCloud Drive — as user-visible files in your own Apple Account — so that local tools running on your own Mac can read it. The developer does not receive, access, or store your HealthKit data on any developer-operated system, and the app has no advertising, no analytics, and no third-party SDKs.

> **Important things to know before you install:**
> - **Uninstalling the app does NOT delete data already synced to your iCloud Drive.** You must delete those files separately via the Files app if you want them removed.
> - **Menstrual cycle data is OFF by default.** It will only be requested or synced if you explicitly enable it in the app's Settings.
> - **If you choose to connect a third-party AI tool** (such as a chat client) to your local data, that tool will process the queries and responses according to **its own** privacy policy, not this one.

---

## Who Develops This App

HealthMirror is developed by Xiao Zhang, an independent developer publishing as **mlyxz** on GitHub. The app is offered free of charge and has no commercial interest in your data.

Contact: support@mlyz.me

---

## What Data the App Reads

With your explicit HealthKit permission, HealthMirror reads the following data from Apple HealthKit on your iPhone:

- **Sleep** (including sleep stages)
- **Activity** (steps and energy burned)
- **Workouts** (workout type, duration, energy)
- **Heart rate** (individual heart rate samples, resting heart rate, heart rate variability)
- **Body weight**
- **Menstrual cycle data** — **disabled by default; requires explicit opt-in in Settings** (see "Menstrual Cycle Data" below)

The app does **not** read:
- Nutritional data
- ECG
- Blood oxygen
- Ambient noise / environmental audio
- Mindfulness or meditation minutes
- Any data outside the categories listed above

The app **does not write any data back to HealthKit.** It is a read-only consumer of HealthKit.

---

## Where Your Data Goes

HealthMirror performs a **user-directed export** of your HealthKit data into user-visible files inside an iCloud Drive container in **your own Apple Account**. The container is named `iCloud.com.mlyz.HealthBridge` (an internal identifier — container IDs are permanent once created, and this one keeps the app's original development name, "Health Bridge"). It is **not** developer-controlled CloudKit storage, and there is no developer-operated server involved.

```
iPhone HealthKit
        ↓
HealthMirror iOS app (your iPhone, in iOS sandbox)
        ↓
iCloud Drive container in your own Apple Account
        ↓  (Apple's iCloud sync, between you and Apple)
Your own Mac (via iCloud Drive)
        ↓  (optional — only if you install it)
Local tools you install on your Mac
        ↓  (optional — only if you connect one)
Third-party AI tools you configure
```

The files in the iCloud Drive container are user-visible: you can view, inspect, or delete them at any time using the iOS Files app or macOS Finder.

---

## What the App Does NOT Do

- The app's **own code does not make outbound network requests**. The only data leaving your iPhone is via Apple's iCloud Drive sync, which is a system service between you and Apple.
- The developer does not **receive, access, or store** your HealthKit data on any **developer-operated system**.
- The app does **not contain analytics SDKs** of any kind.
- The app does **not contain advertising** or advertising SDKs.
- The app does **not contain third-party tracking** or third-party SDKs.

You can independently verify this by inspecting outbound network traffic on your iPhone (for example, using a tool such as Little Snitch on a paired Mac, or via iOS Settings → Cellular / Wi-Fi data counters).

---

## About the App Store Privacy Label

HealthMirror declares **"Data Not Collected"** in its App Store privacy nutrition label. Under Apple's definition, "collect" means data that the developer or a third-party partner can access **for normal app use**. The iCloud Drive sync described above is a system service that happens between you and Apple within your own Apple Account — the developer is not a recipient of that data, and the data is not collected within the meaning of the App Store privacy label.

This applies to the app's normal operation. A user-initiated support email is a separate, user-controlled communication channel — see "If You Contact Support" below for the disclosure that applies to that channel.

---

## Optional Local MCP Server and AI Tools

HealthMirror by itself only exports your data into your iCloud Drive. It does not send any data to AI services.

You may **separately, and at your own choice**, install a local MCP server on your Mac to read these exported files, and connect that MCP server to a third-party AI tool such as a chat client. If you do:

- The local MCP server runs entirely on **your own Mac**. By design it returns query results rather than raw datasets, but you are still in control of what queries are run.
- **Any data, query, or response that you cause to be sent to a third-party AI tool is processed by that tool's provider under that provider's own privacy policy** — not under this Privacy Policy. The developer of HealthMirror has no visibility into or control over that third-party processing.
- You can stop this at any time by uninstalling the local MCP server, disabling the integration in your AI client, or revoking the connection — none of which the developer of HealthMirror is involved in.

This optional path is something **you set up yourself** on your own Mac. The HealthMirror iOS app itself does not connect to any third-party AI service.

---

## Menstrual Cycle Data

Menstrual cycle is a sensitive HealthKit data category. HealthMirror handles it differently from other health data:

- **Disabled by default.** On first install, the app does not request HealthKit authorization for menstrual data and does not sync any menstrual data.
- **Explicit opt-in required.** Unless you both enable the toggle in Settings ("Enable menstrual cycle sync") **and** grant the corresponding HealthKit permission when prompted, HealthMirror will not request, read, or sync menstrual cycle data.
- **Reversible.** You can turn it off at any time in Settings. After being turned off, no new menstrual data will sync.
- **Previously synced data is preserved.** When you turn off the toggle, files already in your iCloud Drive remain there until you delete them via the Files app — this is intentional so that turning the feature off does not destroy data you may want to keep. **If you want those files gone, you must delete them via the Files app.**

---

## Your Control Over Your Data

You have full control at all times. You can:

- **Revoke HealthKit access:** iPhone Settings → Privacy & Security → Health → HealthMirror → toggle off any category. This stops future reads; samples already written to your iCloud Drive are not retroactively removed.
- **Delete synced data files:** Files app → iCloud Drive → HealthMirror folder → delete files (or delete the entire folder).
- **Uninstall the app:** removes the app and its local state on your iPhone. Files in your iCloud Drive remain until you delete them — this is intentional, so uninstalling does not destroy your historical data.
- **Disable menstrual cycle sync:** app Settings → toggle off.

---

## Data Retention

The developer holds no copies of your data, no backups, and no access. There is nothing the developer could delete on your behalf, because there is nothing on a developer-operated system to delete. Your data stays in your iCloud Drive for as long as you choose to keep it.

---

## Children

HealthMirror is not directed at children under the age of 13, or the applicable minimum age in your region (whichever is higher). The app carries an elevated App Store age rating given that it processes sensitive health data, but please note that the rating is an Apple content classification and not an age-verification mechanism.

---

## Apple's Role and iCloud Encryption

The iCloud Drive container used by HealthMirror lives in your own Apple Account. Apple's handling of iCloud data — including transport, storage, replication, and the strength of encryption at rest — is governed by [Apple's Privacy Policy](https://www.apple.com/legal/privacy/) and Apple's iCloud settings on your devices, not by this Privacy Policy.

In particular, whether your iCloud Drive contents are end-to-end encrypted depends on **your own iCloud settings**, including whether you have enabled Apple's [Advanced Data Protection for iCloud](https://support.apple.com/en-us/HT212520). HealthMirror cannot turn this on or off for you.

The HealthMirror developer has no visibility into your Apple Account or your iCloud contents.

---

## If You Contact Support

If you email **support@mlyz.me**, the developer will receive the email address you sent from and the contents of your message, and will use them only to respond to your inquiry. **Please do not paste any HealthKit data, health records, or other sensitive personal information into support emails unless you affirmatively wish to share them with the developer for the purpose of resolving your question.**

Support emails are retained only as long as reasonably necessary to respond to and follow up on your inquiry. You may request deletion of your support correspondence at any time by emailing support@mlyz.me.

---

## Changes to This Policy

If this Privacy Policy changes, the updated version will be posted at the same URL, and the "Effective Date" at the top of this page will be updated. Where appropriate, material changes will also be referenced in the App Store release notes for the next app update.

---

## Contact

Questions or concerns? Email **support@mlyz.me**.
