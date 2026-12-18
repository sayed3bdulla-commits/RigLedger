# التنصيب على Ubuntu 24.04 عبر Tailscale Funnel

ينشر هذا الدليل اللوحة على رابط عام `https://…ts.net` دون فتح منافذ في الراوتر.

**لماذا بدون Docker؟** على جهاز يؤجَّر على Clore قد تُحذف صور Docker خلال ثانية من تنزيلها أو بنائها (خدمة
`clore-hosting`). لذلك تعمل اللوحة هنا كخدمات عادية. لا تعطّل تلك الخدمة. يبقى `docker-compose.yml` صالحًا
لأي جهاز آخر لا يعمل عليه Clore.

يضيف المثبّت مستخدمًا (`gpupanel`) ومجلدًا (`/opt/gpu-platform`) وقاعدة بيانات ودورًا باسم `gpu_platform`.
ولا يلمس قواعد البيانات الأخرى أو البرامج الأخرى أو الجدار الناري.

**تنبيه:** راجع شروط خطة Tailscale التي تستخدمها قبل نشر مشروع يدر دخلًا. يمكن بدلًا من Funnel وضع أي
وكيل عكسي (reverse proxy) بشهادة HTTPS أمام المنفذ `127.0.0.1:8080`.

## 1. تجهيز Tailscale

1. من [صفحة الأجهزة](https://login.tailscale.com/admin/machines) غيّر اسم الجهاز إلى اسم بلا بيانات شخصية،
   مثل `gpu-panel`، لأن الاسم يُنشر في سجل عام عند تفعيل HTTPS.
2. من [صفحة DNS](https://login.tailscale.com/admin/dns) فعّل MagicDNS، ثم Enable HTTPS.

## 2. نقل المشروع

ابنِ الحزمة على جهاز التطوير (`bash scripts/make-release.sh`، تحتاج Node.js) ثم انقلها إلى جهاز Ubuntu:

```bash
scp release/gpu-platform.tar.gz <user>@<ubuntu-host>:~/
```

ثم على جهاز Ubuntu:

```bash
rm -rf ~/gpu-platform && mkdir ~/gpu-platform && tar -xzf ~/gpu-platform.tar.gz -C ~/gpu-platform && cd ~/gpu-platform
```

بعد التنصيب تضيف الأجهزة من زر «إضافة جهاز» في اللوحة: جهاز الكروت يأخذ رمزًا وأمرًا واحدًا تشغّله في
طرفيته (Linux/HiveOS أو Windows) فيتعرف الوكيل على الكروت، وجهاز ASIC يكفيه عنوان IP المحلي.
اختياري: لربط عمّال المجمّع بأجهزتهم عند التنصيب، انسخ `deploy/native/miners.list.example` إلى `miners.list` واملأه.

## 3. التنصيب

```bash
sudo PANEL_TIMEZONE=Asia/Riyadh bash scripts/install-native.sh <your-machine>.<your-tailnet>.ts.net
```

`PANEL_TIMEZONE` اختياري (الافتراضي منطقة الجهاز الزمنية)، وتُغيَّر لاحقًا من الإعدادات.

يستغرق نحو دقيقة، ويجب أن ينتهي بسطر يبدأ بـ `ready:`.

أنشئ حساب المدير. كلمة المرور 12 حرفًا على الأقل، وتُكتب في Terminal فقط:

```bash
sudo bash scripts/create-admin.sh admin
```

## 4. النشر عبر Funnel

```bash
sudo tailscale funnel --bg 8080
```

إذا ظهر رابط، فافتحه ووافق على تفعيل Funnel. سجلات DNS العامة قد تحتاج إلى 10 دقائق. للتحقق:

```bash
tailscale funnel status
```

للإيقاف: `sudo tailscale funnel reset`.

## 5. التحقق من خارج شبكتك

1. افتح الرابط من هاتف على بيانات الجوال، بعد إيقاف Wi-Fi و Tailscale، وسجّل الدخول.
2. من الهاتف نفسه أدخل كلمة مرور خاطئة مرة واحدة، ثم تحقق من عناوين الزوار المسجلة:

```bash
sudo -u postgres psql -d gpu_platform -Atc "select host(ip_address), count(*) from login_attempts group by 1"
```

يجب أن يظهر عنوان هاتفك العام. إذا ظهر `127.0.0.1` فالعنوان الحقيقي لا يصل، وستشترك كل المحاولات في
حد واحد؛ أصلح ذلك قبل الاستمرار.

## التشغيل اليومي

| الغرض | الأمر |
|---|---|
| الحالة | `systemctl status gpu-platform-api nginx postgresql` |
| السجلات | `journalctl -u gpu-platform-api -n 100 -f` |
| إعادة تشغيل اللوحة | `sudo systemctl restart gpu-platform-api` |
| التحديث | انقل الحزمة الجديدة، فكّها، ثم أعد أمر التنصيب. تبقى الأسرار والبيانات. |
| سجل المزامنة | `journalctl -u gpu-platform-sync -n 50` |
| مزامنة فورية | `sudo systemctl start gpu-platform-sync.service` |

## 6. مفتاح Clore

افتح الملف وضع المفتاح بعد `CLORE_API_KEY=`، ولا ترسله لأحد:

```bash
sudo nano /etc/gpu-platform/env
```

```bash
sudo systemctl restart gpu-platform-api
```

ثم اضغط «مزامنة الآن» في صفحة «ربط المنصات» داخل اللوحة، واربط الخادم بجهازه.

## 7. حساب Kryptex

من صفحة «ربط المنصات» اختر «إضافة حساب Kryptex»، واكتب رمز العملة وعنوان المحفظة أو بريد التعدين، ثم
اربط العامل بجهازه. عند أي رفض من Kryptex تتوقف محاولات هذا الحساب 6 ساعات، حتى لا يُحظر عنوانك.

## 8. قراءة الكروت

من صفحة «المراقبة» اضغط «إنشاء رمز الوكيل» وانسخ الرمز، ثم شغّل الأمر التالي والصق الرمز عندما يطلبه:

```bash
sudo bash ~/gpu-platform/scripts/setup-agent.sh
```

الوكيل يقرأ فقط، ولا يغيّر المراوح أو الطاقة.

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

هذا المفتاح لا يستطيع إلا تنزيل النسخ. تُحفظ النسخ في `C:\GPU-Backups`، خارج أي مجلد متزامن مع السحابة، لأنها تحتوي على الحسابات.
تجربة أولى، ثم راجع `C:\GPU-Backups\pull.log`:

```bash
powershell -ExecutionPolicy Bypass -File scripts\windows\pull-backups.ps1 -SshHost <ubuntu-host>
```

للاسترجاع (يأخذ نسخة أمان من الوضع الحالي أولًا):

```bash
sudo bash ~/gpu-platform/scripts/restore-backup.sh /var/backups/gpu-platform/<اسم الملف>.dump
```

للتأكد من عمل النسخ والمزامنة:

```bash
systemctl list-timers 'gpu-platform-*' --no-pager
```

## 10. إضافة جهاز

من صفحة «الأجهزة» أو «المراقبة» (جانب كروت الشاشة) اضغط «إضافة جهاز بأمر واحد» واملأ:

- الاسم والنظام (Ubuntu أو HiveOS أو Windows) ونوع المُعدِّن.
- أمر تشغيل المُعدِّن، ويجب أن يبقى يعمل في الواجهة (foreground). في Windows يُكتب مسار البرنامج فقط، دون خيارات.
- اختياريًا: عنوان المجمّع والعامل.
- كلمة سر الإجراءات.

انسخ الأمر الذي يظهر وشغّله على الجهاز نفسه. على Ubuntu أو HiveOS تُشغّل أمرًا بهذا الشكل، ويمكن أن تضيف بعد الرمز
مستخدمًا (أو `-`) ثم اسم عملية المُعدِّن:

```bash
curl -fsSL https://<عنوان-اللوحة>/agent/install.sh | sudo bash -s -- <الرمز> [user|-] [process]
```

وفي Windows يُشغَّل الأمر الظاهر في PowerShell. الرمز يعمل مرة واحدة خلال ساعة. إن لم يتصل الجهاز بعد، اضغط
«أمر جديد» للحصول على رمز آخر. الجهاز الذي ثُبّت عليه وكيل من قبل يحتفظ به، والمثبّتان يرفضان العمل عليه.

## الترقية إلى هذا الإصدار

- تعمل الترحيلات 0024 إلى 0026 تلقائيًا عند التشغيل.
- الكروت القديمة التي بلا مشروع تُجمَّد: لا تُوزَّع تلقائيًا وتنتظر أن يضعها المالك في مشروع من صفحة «المشاريع».
  حصتها تبقى عند أصحاب الجهاز.
- يتغيّر المستحق لكل شريك بمقدار فرق عملات Clore غير المباعة، وهذا مقصود: العملات غير المباعة لم تعد تحرّك المستحق.
- تأكد أن `PUBLIC_BASE_URL` هو العنوان الذي تصل منه أجهزة التعدين، فأوامر التنصيب تستخدمه.
