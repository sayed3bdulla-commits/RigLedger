# RigLedger

**Self-hosted accounting for GPU and ASIC mining and rental, shared between partners.**

RigLedger tracks what every machine earns and costs, then splits the profit between the people who
own it, down to the cent. It runs on your own server; your data stays with you.

## What it does

- **Machines** — add a GPU machine with one command (Linux, HiveOS, Windows) or an ASIC by its local
  IP. Live temperature, power, load and uptime for each one.
- **Earnings** — income from rental platforms and mining pools, minus platform fees, electricity and
  expenses, per machine and per day.
- **Partners** — any number of partners and projects. Shares follow what each partner put in, per
  machine or per card, with full history.
- **Monthly dues and invoices** — each month settled on its own, part payments, real electricity
  bills, and a PDF invoice per partner.
- **Market** — public GPU rental prices and demand, to compare renting and mining.
- **Any currency, any time zone** — USD plus your local currency, with its rate set by hand or
  updated daily.
- **Secure by default** — an owner-held action password for every change, an audit log, undo, and
  daily backups.

Interface in English and Arabic.

**Supported platforms:** Clore.ai, Salad, Kryptex pool, and ASICs that speak the cgminer API or
IceRiver's web page. Platforms are read only; the panel never signs in on your behalf.

## Install

You need an always-on Linux machine (Ubuntu 24.04 recommended) and an HTTPS address in front of it
(Caddy, nginx + certbot, Cloudflare Tunnel or Tailscale Funnel).

**Native (recommended)**

```bash
bash scripts/make-release.sh                 # build the release
# copy release/gpu-platform.tar.gz to the server, unpack it, then:
sudo bash scripts/install-native.sh panel.example.com
sudo bash scripts/create-admin.sh <user>
```

**Docker**

```bash
git clone https://github.com/sayed3bdulla-commits/RigLedger.git && cd RigLedger
bash scripts/setup-env.sh panel.example.com
docker compose up -d --build
docker compose exec api python -m app.cli create-admin --username <user>
```

Point your HTTPS proxy at `http://127.0.0.1:8080`, sign in, and add your machines from
**Earnings & machines → Add machine**.

Full guide: [docs/INSTALL.md](docs/INSTALL.md) · Settings: [.env.example](.env.example)

## Built with

FastAPI, SQLAlchemy and PostgreSQL · React, TypeScript and Mantine.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). MIT License.

---

## بالعربية

**RigLedger** نظام محاسبة تشغّله على سيرفرك الخاص، لأجهزة تعدين وتأجير كروت الشاشة وأجهزة ASIC
المشتركة بين شركاء. يحسب دخل ومصاريف كل جهاز، ويوزّع الربح على الملّاك بدقة إلى السنت.

**المزايا:**

- **الأجهزة:** جهاز الكروت يُضاف بأمر واحد (Linux وHiveOS وWindows)، وجهاز ASIC بعنوان IP المحلي.
  الحرارة والطاقة والحمل ووقت التشغيل لكل جهاز مباشرة.
- **الأرباح:** دخل منصات التأجير ومجمّعات التعدين، بعد خصم الرسوم والكهرباء والمصاريف، لكل جهاز ولكل يوم.
- **الشركاء:** شركاء ومشاريع بلا حد، والحصص حسب مساهمة كل شريك، مع حفظ التاريخ كاملًا.
- **المستحقات والفواتير:** كل شهر يُسدَّد لوحده، مع دفعات جزئية وفواتير كهرباء حقيقية وفاتورة PDF لكل شريك.
- **السوق:** أسعار تأجير الكروت والطلب عليها، للمقارنة بين التأجير والتعدين.
- **أي عملة وأي منطقة زمنية:** الدولار مع عملتك المحلية، وسعرها يدويًا أو يتحدّث يوميًا.
- **الحماية:** كلمة سر للإجراءات بيد المالك، وسجل تدقيق، وتراجع، ونسخ احتياطي يومي.

**المنصات المدعومة:** Clore.ai وSalad ومجمّع Kryptex، وأجهزة ASIC التي تدعم cgminer أو صفحة IceRiver.
القراءة فقط، واللوحة لا تسجّل الدخول نيابة عنك.

**التثبيت:** الدليل الكامل في [docs/INSTALL_UBUNTU.md](docs/INSTALL_UBUNTU.md).

الرخصة: MIT.
