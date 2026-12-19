# التنصيب على Ubuntu 24.04

ينصّب هذا الدليل اللوحة كخدمات عادية على Ubuntu (بدون Docker)، ثم ينشرها على عنوان HTTPS عام. الدليل
الإنجليزي، مع طريقة Docker، في [INSTALL.md](INSTALL.md).

**لماذا بدون Docker؟** هذا التنصيب يشمل المزامنة وقراءة أجهزة ASIC ووكيل الكروت على جهاز اللوحة والنسخ
الاحتياطي اليومي. وعلى جهاز يؤجَّر على Clore قد تحذف خدمة `clore-hosting` صور Docker خلال ثانية من تنزيلها؛
لا تعطّل تلك الخدمة.

يضيف المثبّت مستخدمًا (`gpupanel`) ومجلدًا (`/opt/gpu-platform`) وقاعدة بيانات ودورًا باسم `gpu_platform`،
ولا يلمس قواعد البيانات الأخرى أو البرامج الأخرى أو الجدار الناري. إعادة تشغيله تحافظ على الأسرار والبيانات.

## 1. نقل المشروع

ابنِ الحزمة على جهاز التطوير (`bash scripts/make-release.sh`، تحتاج Node.js 22) ثم انقلها إلى جهاز Ubuntu:

```bash
scp release/gpu-platform.tar.gz <user>@<ubuntu-host>:~/
```

ثم على جهاز Ubuntu:

```bash
rm -rf ~/gpu-platform && mkdir ~/gpu-platform && tar -xzf ~/gpu-platform.tar.gz -C ~/gpu-platform && cd ~/gpu-platform
```

## 2. التنصيب

```bash
sudo PANEL_TIMEZONE=Europe/Berlin bash scripts/install-native.sh panel.example.com
```

- `panel.example.com` هو اسم المضيف العام الذي ستُفتح منه اللوحة (انظر القسم 4).
- `PANEL_TIMEZONE` اختياري: أي منطقة زمنية بصيغة IANA، والافتراضي منطقة الجهاز (وإلا UTC)، وتُغيَّر لاحقًا من
  «الإعدادات ← عام».
- `PANEL_CJK_FONTS=1` اختياري: يضيف خطوط الصينية واليابانية والكورية للفواتير.

يستغرق نحو دقيقة، ويجب أن ينتهي بسطر يبدأ بـ `ready:`.

## 3. حساب المالك

اختر اسم مستخدم خاصًا بك (لا تستخدم `admin`). كلمة المرور 12 حرفًا على الأقل، وتُكتب في Terminal فقط:

```bash
sudo bash scripts/create-admin.sh <اسم-المستخدم>
```

أول حساب هو **المالك**: وحده يضع كلمة سر الإجراءات من «الإعدادات ← عام»، وكل تغيير في اللوحة يطلبها. ادخل
وضعها قبل أي شيء آخر.

## 4. العنوان العام (HTTPS)

اللوحة تستمع على `127.0.0.1:8080` فقط. اختر واحدًا مما يلي ليعطيها عنوانًا عامًا:

- **وكيل عكسي بشهادة** على جهاز منافذه 80 و443 مفتوحة، مثل Caddy (يأخذ الشهادة وحده):
  `panel.example.com { reverse_proxy 127.0.0.1:8080 }`، أو nginx مع certbot.
- **Cloudflare Tunnel** (بدون فتح منافذ، والنطاق على Cloudflare): أنشئ نفقًا من لوحة Cloudflare، وثبّت
  `cloudflared` بالأمر الذي تعرضه، وأضف اسمًا عامًا `panel.example.com` ← `http://127.0.0.1:8080`.
- **Tailscale Funnel** (بدون فتح منافذ وبدون نطاق؛ العنوان `<الجهاز>.<الشبكة>.ts.net`):
  1. من [صفحة الأجهزة](https://login.tailscale.com/admin/machines) غيّر اسم الجهاز إلى اسم بلا بيانات شخصية،
     مثل `gpu-panel`، لأن الاسم يُنشر في سجل عام عند تفعيل HTTPS.
  2. من [صفحة DNS](https://login.tailscale.com/admin/dns) فعّل MagicDNS، ثم Enable HTTPS.
  3. نصّب بهذا الاسم ثم شغّل `sudo tailscale funnel --bg 8080`، وتحقق بـ `tailscale funnel status`
     (للإيقاف: `sudo tailscale funnel reset`). سجلات DNS العامة قد تحتاج إلى 10 دقائق. راجع شروط خطة
     Tailscale قبل نشر مشروع يدر دخلًا.

في كل الحالات يجب أن يمرّر الوسيط عنوان الزائر في `X-Forwarded-For` (الثلاثة أعلاه تفعل ذلك). ويجب أن يكون
`PUBLIC_BASE_URL` هو العنوان الذي تصل منه أجهزتك، لأن أوامر التنصيب التي تعرضها اللوحة تستخدمه.

## 5. التحقق من خارج شبكتك

1. افتح الرابط من هاتف على بيانات الجوال، بعد إيقاف Wi-Fi وأي VPN، وسجّل الدخول.
2. من الهاتف نفسه أدخل كلمة مرور خاطئة مرة واحدة، ثم تحقق من عناوين الزوار المسجلة:

```bash
sudo -u postgres psql -d gpu_platform -Atc "select host(ip_address), count(*) from login_attempts group by 1"
```

يجب أن يظهر عنوان هاتفك العام. إذا ظهر `127.0.0.1` فقط فالعنوان الحقيقي لا يصل، وستشترك كل المحاولات في
حد واحد؛ أصلح ذلك قبل الاستمرار.

## 6. مفتاح Clore

افتح الملف وضع المفتاح بعد `CLORE_API_KEY=`، ولا ترسله لأحد:

```bash
sudo nano /etc/gpu-platform/env
sudo systemctl restart gpu-platform-api
```

ثم اضغط «تحديث البيانات» أعلى الصفحة، واربط الخادم بجهازه من «الإعدادات ← ربط المنصات». المفتاح يُستخدم
للقراءة فقط. ويمكن استيراد سجل أرباح Clore من ملف CSV الذي تصدّره لوحة Clore.

## 7. حساب Kryptex

من «الإعدادات ← ربط المنصات» أضف حساب Kryptex، واكتب رمز العملة وعنوان المحفظة أو بريد التعدين، ثم اربط
العامل بجهازه. عند أي رفض من Kryptex تتوقف محاولات هذا الحساب 6 ساعات، حتى لا يُحظر عنوانك.

## 8. إضافة جهاز

من صفحة «الأرباح والأجهزة» اضغط «إضافة جهاز»:

- **جهاز كروت شاشة** (Linux أو HiveOS أو Windows): اسم اختياري، ثم انسخ الأمر الواحد الذي يظهر وشغّله في
  طرفية الجهاز (في Linux وHiveOS بصلاحية sudo، وفي Windows من PowerShell). الرمز الذي فيه يبقى صالحًا حتى
  يُستخدم أو تنشئ رمزًا جديدًا لهذا الجهاز. يتعرف الوكيل على الكروت (`nvidia-smi`) ويرسل الحرارة والطاقة
  والحمل كل دقيقة، ويقرأ فقط: لا يغيّر المراوح أو الطاقة أو السرعات. لتبديل رمز جهاز، أنشئ له رمزًا جديدًا
  وشغّل الأمر الجديد.
- **جهاز اللوحة نفسه** (إن كان فيه كروت NVIDIA): أضفه بالطريقة نفسها وشغّل الأمر عليه. يرى المثبّت أن اللوحة
  موجودة، فيعطي الوكيل الذي جاء معها رمزه فقط.
- **جهاز ASIC**: اسم اختياري وعنوان IP المحلي. تسأله اللوحة عن حالته كل دقيقة (واجهة cgminer على المنفذ
  4028 أو صفحة IceRiver).

اختياري: لربط عمّال المجمّع بأجهزتهم عند التنصيب، انسخ `deploy/native/miners.list.example` إلى `miners.list`
واملأه قبل التنصيب.

## 9. النسخ الاحتياطي

على جهاز اللوحة تُنشأ نسخة يوميًا الساعة 03:30 في `/var/backups/gpu-platform`. ولنسخها خارج الجهاز، شغّل هذا
على Windows من PowerShell، داخل مجلد المشروع:

```bash
powershell -ExecutionPolicy Bypass -File scripts\windows\setup-backup-pull.ps1 -SshHost <ubuntu-host>
```

انسخ السطر الذي يبدأ بـ `ssh-ed25519` وضعه بين علامتي التنصيص في هذا الأمر على جهاز Ubuntu:

```bash
sudo bash ~/gpu-platform/scripts/add-backup-key.sh "ssh-ed25519 ..."
```

هذا المفتاح لا يستطيع إلا تنزيل النسخ. تُحفظ النسخ في `C:\GPU-Backups`، خارج أي مجلد متزامن مع السحابة، لأنها
تحتوي على الحسابات. تجربة أولى، ثم راجع `C:\GPU-Backups\pull.log`:

```bash
powershell -ExecutionPolicy Bypass -File scripts\windows\pull-backups.ps1 -SshHost <ubuntu-host>
```

للاسترجاع (يأخذ نسخة أمان من الوضع الحالي أولًا):

```bash
sudo bash ~/gpu-platform/scripts/restore-backup.sh /var/backups/gpu-platform/<اسم الملف>.dump
```

## التشغيل اليومي

| الغرض | الأمر |
|---|---|
| الحالة | `systemctl status gpu-platform-api nginx postgresql` |
| السجلات | `journalctl -u gpu-platform-api -n 100 -f` |
| إعادة تشغيل اللوحة | `sudo systemctl restart gpu-platform-api` |
| التحديث | انقل الحزمة الجديدة، فكّها، ثم أعد أمر التنصيب. تبقى الأسرار والبيانات، والترحيلات تعمل وحدها. |
| سجل المزامنة | `journalctl -u gpu-platform-sync -n 50` |
| مزامنة فورية | `sudo systemctl start gpu-platform-sync.service` أو «تحديث البيانات» في اللوحة |
| المؤقتات | `systemctl list-timers 'gpu-platform-*' --no-pager` |
| هل يعود كل شيء بعد إعادة التشغيل؟ | `sudo bash scripts/check-boot.sh` |

تقريران للقراءة فقط، آمنان للمشاركة (بلا مفاتيح أو رموز أو عناوين محافظ أو بيانات مستأجرين):
`sudo bash scripts/diagnose.sh` يعرض آخر ما وصل من Clore (حالة الخادم والأسعار والساعات والأرصدة)، و
`sudo bash scripts/diagnose-stats.sh` يعرض الأرقام التي خلف الصفحات (الأجهزة والكروت ومشاريعها، وآخر 8 أيام
لكل جهاز، وما وصل اليوم، وآخر القراءات).

للأنظمة القديمة: جهاز جُهّز بمُعدِّن قبل أن تحذف اللوحة زر التعدين يحتفظ بـ `gpu-platform-miner-control.timer`
أو بإعدادات المُعدِّن في وكيله، وهي تُبقي المُعدِّن يعمل ولا تحتاج منك شيئًا. التنصيبات الجديدة لا تستخدمها.
