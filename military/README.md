# ChatGPT Military SheerID Verification Module (مفعل)

## 📋 Overview

وحدة التحقق العسكري لـ ChatGPT مع SheerID. تدفق التحقق العسكري يختلف عن الطالب/المعلم، يتطلب استدعاء واجهة إضافية لجمع حالة military قبل تقديم المعلومات الشخصية.

## 🔄 Verification Flow

### الخطوة الأولى: جمع حالة العسكري (collectMilitaryStatus)

قبل تقديم نموذج المعلومات الشخصية، يجب استدعاء هذه الواجهة لتعيين حالة العسكري.

**معلومات الطلب**:
- **الرابط**: `https://services.sheerid.com/rest/v2/verification/{verificationId}/step/collectMilitaryStatus`
- **الطريقة**: `POST`
- **المعاملات**:
```json
{
    "status": "VETERAN"
}
```

**مثال على الاستجابة**:
```json
{
    "verificationId": "{verification_id}",
    "currentStep": "collectInactiveMilitaryPersonalInfo",
    "errorIds": [],
    "segment": "military",
    "subSegment": "veteran",
    "locale": "en-US",
    "country": null,
    "created": 1766539517800,
    "updated": 1766540141435,
    "submissionUrl": "https://services.sheerid.com/rest/v2/verification/{verification_id}/step/collectInactiveMilitaryPersonalInfo",
    "instantMatchAttempts": 0
}
```

**الحقول الأساسية**:
- `submissionUrl`: الرابط المستخدم في الخطوة التالية
- `currentStep`: الخطوة الحالية، يجب أن تصبح `collectInactiveMilitaryPersonalInfo`

---

### الخطوة الثانية: جمع المعلومات الشخصية للعسكري غير النشط (collectInactiveMilitaryPersonalInfo)

استخدم `submissionUrl` من استجابة الخطوة الأولى لتقديم المعلومات الشخصية.

**معلومات الطلب**:
- **الرابط**: من `submissionUrl` في استجابة الخطوة الأولى
  - مثال: `https://services.sheerid.com/rest/v2/verification/{verificationId}/step/collectInactiveMilitaryPersonalInfo`
- **الطريقة**: `POST`
- **المعاملات**:
```json
{
    "firstName": "name",
    "lastName": "name",
    "birthDate": "1939-12-01",
    "email": "your mail",
    "phoneNumber": "",
    "organization": {
        "id": 4070,
        "name": "Army"
    },
    "dischargeDate": "2025-05-29",
    "locale": "en-US",
    "country": "US",
    "metadata": {
        "marketConsentValue": false,
        "refererUrl": "",
        "verificationId": "",
        "flags": "{\"doc-upload-considerations\":\"default\",\"doc-upload-may24\":\"default\",\"doc-upload-redesign-use-legacy-message-keys\":false,\"docUpload-assertion-checklist\":\"default\",\"include-cvec-field-france-student\":\"not-labeled-optional\",\"org-search-overlay\":\"default\",\"org-selected-display\":\"default\"}",
        "submissionOptIn": "By submitting the personal information above, I acknowledge that my personal information will be collected under the privacy policy of the business from which I am seeking a discount..."
    }
}
```

**说明 الحقول الأساسية**:
- `firstName`: الاسم الأول
- `lastName`: اللقب
- `birthDate`: تاريخ الميلاد، تنسيق `YYYY-MM-DD`
- `email`: عنوان البريد الإلكتروني
- `phoneNumber`: رقم الهاتف (يمكن أن يكون فارغًا)
- `organization`: معلومات المنظمة العسكرية
- `dischargeDate`: تاريخ التسريح، تنسيق `YYYY-MM-DD`
- `locale`: اللغة والمنطقة، افتراضيًا `en-US`
- `country`: رمز الدولة، افتراضيًا `US`
- `metadata`: معلومات الوصف (تحتوي على نص سياسة الخصوصية وغيرها)

---

## 🎖️ قائمة المنظمات العسكرية

الخيارات المتاحة للمنظمات العسكرية:

| المعرف | الاسم | النوع |
|--------|-------|-------|
| 4070 | Army | MILITARY |
| 4073 | Air Force | MILITARY |
| 4072 | Navy | MILITARY |
| 4071 | Marine Corps | MILITARY |
| 4074 | Coast Guard | MILITARY |
| 4544268 | Space Force | MILITARY |

---

## 🔑 نقاط التنفيذ

1. **يجب التنفيذ بالتسلسل**: يجب استدعاء `collectMilitaryStatus` أولاً، ثم الحصول على `submissionUrl` قبل استدعاء `collectInactiveMilitaryPersonalInfo`
2. **معلومات المنظمة**: حقل `organization` يحتاج إلى `id` و `name` من القائمة أعلاه
3. **تنسيق التاريخ**: `birthDate` و `dischargeDate` يجب أن يكونا بتنسيق `YYYY-MM-DD`
4. **البيانات الوصفية**: حقل `submissionOptIn` في `metadata` يحتوي على نص سياسة الخصوصية، يحتاج إلى استخلاصه أو构造ه من الطلب الأصلي

---

## 📝 حالة التنفيذ

- [x] تنفيذ واجهة `collectMilitaryStatus`
- [x] تنفيذ واجهة `collectInactiveMilitaryPersonalInfo`
- [x] إضافة منطق اختيار المنظمة العسكرية
- [x] توليد المعلومات الشخصية المطلوبة (الاسم، تاريخ الميلاد، البريد الإلكتروني)
- [x] توليد تاريخ التسريح بنطاق زمني معقول
- [x] معالجة البيانات الوصفية
- [x] التكامل مع نظام أوامر البوت الرئيسي (`/verify6`)
