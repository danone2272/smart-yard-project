"""Слой подключения умных устройств («Умный дом»).

Сейчас оборудование НЕ подключено, поэтому используется DemoAdapter: он только имитирует ответы устройств, а состояния
и события хранятся в базе данных. Страницы раздела честно помечены как «демонстрационный режим».

Чтобы подключить настоящие устройства, реализуйте класс-наследник Adapter (методы open_door, set_barrier, call_elevator)
и верните его из get_adapter() — страницы и журналы менять не придётся."""
import os
import random


class Adapter:
    name = "не задан"
    is_demo = False

    def open_door(self):
        raise NotImplementedError

    def set_barrier(self, state):
        raise NotImplementedError

    def call_elevator(self, device, floor):
        raise NotImplementedError


class DemoAdapter(Adapter):
    name = "демонстрационный режим"
    is_demo = True

    def open_door(self):
        return dict(ok=True, simulated=True)

    def set_barrier(self, state):
        return dict(ok=True, simulated=True, state=state)

    def call_elevator(self, device, floor):
        return dict(ok=True, simulated=True, eta=random.randint(8, 25))


def get_adapter():
    """Единственная точка выбора драйвера. Переменная окружения SMART_MODE зарезервирована под реальные адаптеры."""
    return DemoAdapter()
