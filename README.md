# 🚀 AntiUniTest — Universal Imtihon Bazalari, Anki & Reyting Platformasi

OTM va tibbiyot talabalari uchun istalgan tayyor test bazasini (`.docx` yoki `.txt`) **AI xarajatisiz** o'qib, avtomatik **mavzularga ajratadigan**, **Anki SRS + Hemis Imtihon Simulyatori + 🏆 Reyting** bilan yodlash imkonini beruvchi va **Click / Payme (`24,990 so'm` bir martalik to'lov)** tizimiga ega tayyor veb-platforma.

---

## ✨ Asosiy Imkoniyatlar
- **📄 Universal Baza Parser (0 so'm AI xarajati):**
  - Hemis (`++++` / `====` va `#`), MyTest / Indigo (`# / + / -`, 1–5+ to'g'ri javobli), Word `.docx` ichida **qalin (`Bold`)**, **rangli (`Color`)**, **fonli (`Highlight`)** yoki **tagi chizilgan** javoblar, `*A) / +B)` hamda oxirida javob kaliti bor testlarni avtomatik taniydi.
- **🧠 Avtomatik Mavzulashtirish (TF-IDF + Dynamic Programming):**
  - Bazadagi mavzu o'zgarish chegaralarini topib, bo'limlarga ajratadi va eng asosiy atamalar bilan avtomatik nomlaydi (yuklash paytida nomlarni tahrirlash ham mumkin).
- **🏆 Jonli Talabalar Reytingi (Leaderboard):**
  - Kim nechta savol yodlagani (`+10 XP` yodlangan, `+3 XP` jarayondagi savol), Top-3 shohsupa (🥇🥈🥉), umumiy va har bir baza kesimidagi reyting!
- **💎 Bir Martalik To'lov (`24,990 so'm`) — Click + Payme + Promo-kod:**
  - Bepul foydalanuvchilar har bir bazaning dastlabki **15 ta savolini Demo** sifatida ishlatib ko'radi.
  - To'liq kirish uchun rasmiy **Click SHOP API**, **Payme Merchant JSON-RPC 2.0**, **Test (Sandbox) simulyatori** va **Admin Promo-kod** tizimi mavjud.

---

## 💻 1. Kompyuterda (Lokal) Ishga Tushirish
Qo'shimcha hech qanday kutubxona (`pip install`) talab qilinmaydi!
1. `ishga_tushirish.bat` faylini ikki marta bosing (yoki terminalda `python backend/server.py` buyrug'ini bering).
2. Brauzerda oching: **http://localhost:8000**
3. **Admin kirish:**
   - Login: `admin`
   - Parol: `admin123`

---

## ☁️ 2. GitHub (`antiunitest`) + Vercel ga Joylash (2 daqiqada)

### 1-qadam: GitHub'ga yuklash
GitHub'da yangi `antiunitest` nomli repository yarating va ushbu papka ichida terminal ochib quyidagilarni kiriting:
```bash
git init
git add .
git commit -m "Initial AntiUniTest platform"
git branch -M main
git remote add origin https://github.com/SIZNING_USERNAME/antiunitest.git
git push -u origin main
```

### 2-qadam: Vercel'ga ulash va Ma'lumotlar bazasini (Bepul Postgres) yoqish
1. [vercel.com](https://vercel.com) ga kiring -> **Add New Project** -> GitHub'dagi `antiunitest` reponi tanlab **Deploy** tugmasini bosing.
2. Foydalanuvchilar, yuklangan bazalar, 🏆 Reyting va to'lovlar doimiy saqlanishi uchun Vercel loyihangiz ichida **Storage** bo'limiga kiring -> **Connect Store** -> **Neon (Serverless Postgres)** yoki **Supabase** (Bepul tarif) ni tanlab **Connect** tugmasini bosing (`POSTGRES_URL` avtomatik ulanadi!).
3. Vercel **Settings → Environment Variables** bo'limiga quyidagilarni qo'shing (xavfsizlik uchun o'z parolingizni qo'ying):
   - `ADMIN_PHONE` = `admin` (yoki telefon raqamingiz)
   - `ADMIN_PASSWORD` = `kuchli_parol_yozing`
4. **Deployments → Redeploy** tugmasini bir marta bosing — tayyor!

---

## 💳 3. Rasmiy Click va Payme Ulash
YTT yoki MChJ merchant kabinetidan kalitlarni olgach, saytdagi **🛡 Admin Panel** ichidan (yoki Vercel Environment Variables orqali) kiriting va **To'lov rejimini** `Haqiqiy Click / Payme Merchant (Production)` holatiga o'tkazing:

- **Click Merchant Kabineti uchun manzillar:**
  - Prepare URL: `https://SIZNING-DOMEN.vercel.app/api/payments/click/prepare`
  - Complete URL: `https://SIZNING-DOMEN.vercel.app/api/payments/click/complete`
- **Payme Business (`merchant.paycom.uz`) uchun manzil:**
  - Endpoint URL: `https://SIZNING-DOMEN.vercel.app/api/payments/payme`
  - Parametr (`Account` maydoni): `user_id`
