from Core.Network.proxy import ProxyProvider
import curl_cffi

pp = ProxyProvider('io/input/proxies.txt')
proxy = pp.get()
print(f'Testing proxy: {proxy[:60]}...')

try:
    session = curl_cffi.Session(impersonate='chrome')
    session.proxies = {'http': proxy, 'https': proxy}
    r = session.get('https://discord.com/api/v9/experiments', timeout=10)
    print(f'Status: {r.status_code}')
    print('Proxy WORKS!')
except Exception as e:
    print(f'Proxy FAILED: {e}')