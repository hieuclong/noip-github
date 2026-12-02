import base64
import hashlib
import hmac
import os
import re
import struct
import subprocess
import time
import requests
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# --- CONFIGURATION ---
USERNAME = os.environ['NOIP_USERNAME']
PASSWORD = os.environ['NOIP_PASSWORD']
NOIP_2FA_SECRET = os.environ.get('NOIP_2FA_SECRET', '').replace(" ", "").strip().upper()
TELEGRAM_TOKEN = os.environ.get('TELEGRAM_TOKEN')
TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID')


def generate_totp_code(secret: str, for_time: float | None = None, digits: int = 6, interval: int = 30) -> str:
    """Sinh mã TOTP chuẩn RFC 6238 (SHA-1), hỗ trợ cả secret Base32 < 112 bits."""
    clean_secret = "".join(secret.split()).upper()
    if not clean_secret:
        raise ValueError("Thiếu biến môi trường NOIP_2FA_SECRET.")

    padded_secret = clean_secret + "=" * ((8 - len(clean_secret) % 8) % 8)
    key = base64.b32decode(padded_secret, casefold=True)

    timestamp = int(for_time if for_time is not None else time.time())
    counter = timestamp // interval
    msg = struct.pack(">Q", counter)

    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary_code = (
        ((digest[offset] & 0x7F) << 24)
        | ((digest[offset + 1] & 0xFF) << 16)
        | ((digest[offset + 2] & 0xFF) << 8)
        | (digest[offset + 3] & 0xFF)
    )
    return str(binary_code % (10 ** digits)).zfill(digits)


def get_chrome_major_version():
    """Tự động kiểm tra phiên bản Chrome chính trên runner Linux"""
    try:
        output = subprocess.check_output(["google-chrome", "--version"]).decode("utf-8")
        match = re.search(r"(\d+)\.", output)
        if match:
            return int(match.group(1))
    except Exception as e:
        print(f"⚠️ Không tự lấy được Chrome version: {e}")
    return None


def send_telegram(message, photo_path=None):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    if photo_path and os.path.exists(photo_path):
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
        try:
            with open(photo_path, 'rb') as photo:
                files = {'photo': photo}
                data = {'chat_id': TELEGRAM_CHAT_ID, 'caption': message}
                requests.post(url, data=data, files=files, timeout=15)
            return
        except Exception as e:
            print(f"❌ Failed to send Telegram photo: {e}")

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": message}, timeout=10)
    except Exception:
        pass


def enter_otp_native(driver, otp_code):
    """Mô phỏng nhập OTP qua Native JS Event tương thích hoàn hảo với React Form"""
    inputs = [i for i in driver.find_elements(By.TAG_NAME, "input") if i.is_displayed()]

    if len(inputs) >= 6:
        print(f"🧩 Đang truyền 6 số OTP ({otp_code}) vào các ô riêng biệt qua Native Event...")
        for i in range(6):
            digit = otp_code[i]
            inp = inputs[i]
            driver.execute_script("""
                var el = arguments[0];
                var val = arguments[1];
                var valueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                valueSetter.call(el, val);
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new KeyboardEvent('keydown', { key: val, bubbles: true }));
                el.dispatchEvent(new KeyboardEvent('keyup', { key: val, bubbles: true }));
            """, inp, digit)
            time.sleep(0.15)

        time.sleep(1.5)
        try:
            btn = driver.find_element(By.XPATH, "//button[@type='submit' or contains(text(), 'Verify') or contains(text(), 'Submit')]")
            driver.execute_script("arguments[0].click();", btn)
            print("🎯 Đã bấm nút Submit bằng JavaScript thành công.")
        except Exception:
            print("⚠️ Không tìm thấy nút submit, gửi lệnh ENTER qua ô cuối...")
            inputs[5].send_keys(Keys.ENTER)

    elif len(inputs) == 1:
        print(f"📝 Đang truyền OTP ({otp_code}) vào ô nhập dạng liền...")
        driver.execute_script("""
            var el = arguments[0];
            var val = arguments[1];
            var valueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
            valueSetter.call(el, val);
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        """, inputs[0], otp_code)
        inputs[0].send_keys(Keys.ENTER)


def renew():
    options = uc.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

    print("🤖 Khởi tạo Trình duyệt Undetected Chrome...")
    chrome_version = get_chrome_major_version()

    if chrome_version:
        print(f"🔍 Khóa phiên bản ChromeDriver khớp với Chrome hệ thống: v{chrome_version}")
        driver = uc.Chrome(options=options, version_main=chrome_version)
    else:
        driver = uc.Chrome(options=options)

    driver.set_window_size(1280, 1024)
    wait = WebDriverWait(driver, 30)

    try:
        # 1. MỞ TRANG ĐĂNG NHẬP
        print("Opening No-IP Login Page...")
        driver.get("https://www.noip.com/login")
        time.sleep(4)

        print("Filling login form...")
        username_field = wait.until(EC.element_to_be_clickable((By.NAME, "username")))
        username_field.click()
        username_field.send_keys(USERNAME)
        print("🎯 Đã điền xong Username")

        password_field = wait.until(EC.element_to_be_clickable((By.NAME, "password")))
        password_field.click()
        password_field.send_keys(PASSWORD)
        print("🎯 Đã điền xong Password")

        print("Submitting login form via Enter key...")
        password_field.send_keys(Keys.ENTER)
        time.sleep(6)

        current_url = driver.current_url.lower()
        print(f"📍 URL hiện tại sau khi gửi tài khoản: {driver.current_url}")

        # 2. XỬ LÝ 2FA
        if "2fa" in current_url or "verify" in current_url:
            if not NOIP_2FA_SECRET:
                driver.save_screenshot("2fa_error.png")
                raise Exception("Phát hiện trang đòi mã xác minh nhưng thiếu NOIP_2FA_SECRET!")

            print("🔐 Tính toán mã OTP...")

            # Kiểm tra thời gian chu kỳ 30 giây để tránh lệch mã
            time_remaining = 30 - (int(time.time()) % 30)
            if time_remaining < 5:
                print(f"⏳ Mã OTP sắp hết hạn (còn {time_remaining}s), tạm dừng {time_remaining + 1}s chờ mã mới...")
                time.sleep(time_remaining + 1)

            otp_code = generate_totp_code(NOIP_2FA_SECRET)
            print(f"🔑 Mã OTP khởi tạo: {otp_code}")

            enter_otp_native(driver, otp_code)
            print("⏳ Đã gửi OTP, đang chờ hệ thống duyệt phiên và tự chuyển hướng...")

        # 3. TỰ ĐỘNG CHỜ ĐIỀU HƯỚNG TỚI MY.NOIP.COM
        print("🚀 Đang đợi hệ thống cấp Token và chuyển tới Dashboard...")
        try:
            wait.until(EC.url_contains("my.noip.com"))
        except Exception as timeout_err:
            driver.save_screenshot("timeout_error.png")
            raise Exception("Timeout không chuyển được hướng về my.noip.com. Đã lưu ảnh màn hình vào timeout_error.png") from timeout_err

        time.sleep(8)

        if "dynamic-dns" not in driver.current_url:
            driver.get("https://my.noip.com/dynamic-dns")
            time.sleep(6)

        print(f"📍 URL hiện tại: {driver.current_url}")

        if "login" in driver.current_url.lower() and "my.noip.com" not in driver.current_url:
            driver.save_screenshot("dashboard_failed.png")
            raise Exception("Bị đá về trang đăng nhập! Phiên làm việc không được chấp nhận.")

        # 4. GIA HẠN HOST
        print("Checking for hosts to renew...")
        time.sleep(3)
        confirm_buttons = driver.find_elements(By.XPATH, "//button[contains(text(), 'Confirm')]")

        if len(confirm_buttons) > 0:
            count = 0
            for btn in confirm_buttons:
                driver.execute_script("arguments[0].click();", btn)
                count += 1
                time.sleep(2)
            success_msg = f"🎉 Success! Đã tự động gia hạn thành công {count} tên miền trên No-IP."
            print(success_msg)
            send_telegram(success_msg)
        else:
            success_msg = "✅ Đăng nhập thành công. Không có tên miền nào cần bấm gia hạn hôm nay."
            print(success_msg)
            send_telegram(success_msg)

    except Exception as e:
        error_msg = f"⚠️ No-IP Bot Thất Bại!\nLỗi: {str(e)}"
        print(error_msg)
        try:
            driver.save_screenshot("error.png")
        except Exception:
            pass
        photo = "error.png" if os.path.exists("error.png") else None
        send_telegram(error_msg, photo_path=photo)
        raise e
    finally:
        driver.quit()


if __name__ == "__main__":
    renew()
