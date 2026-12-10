import asyncio, sys
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.house_arrest import HouseArrestService

BID = "cn.ninebot.segway"

VARIANTS = [
    {"Command": "VendContainer", "Identifier": BID},
    {"Command": "VendContainer", "Identifier": BID, "ClientOptions": {"ApplicationIdentifier": "DNJB983JK4." + BID}},
    {"Command": "VendContainer", "Identifier": BID, "ApplicationIdentifier": "DNJB983JK4." + BID},
    {"Command": "VendContainer", "Identifier": BID, "ContainerType": "Data"},
    {"Command": "VendDocuments", "Identifier": BID, "ContainerType": "Data"},
]

async def main():
    lk = await create_using_usbmux()
    try:
        for v in VARIANTS:
            svc = HouseArrestService(lk)
            try:
                await svc.connect()
                resp = await svc.service.send_recv_plist(v)
                print(f'{v}  ->  {resp}')
            except Exception as e:
                print(f'{v}  ->  EXC {type(e).__name__}: {e}')
            finally:
                try: await svc.close()
                except Exception: pass
    finally:
        await lk.close()

asyncio.run(main())
