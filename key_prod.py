#Domain model

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional, Deque, List
from abc import ABC, abstractmethod
import random
from collections import deque

class Quality(Enum):
    OK = auto()
    DEFECTIVE = auto()

@dataclass
class Part:
    name: str
    serial: int
    quality: Quality = Quality.OK

@dataclass
class Keyboard:
    serial: int
    keys: Optional[Part] = None
    pcb: Optional[Part] = None
    switches: Optional[Part] = None
    case: Optional[Part] = None
    cable: Optional[Part] = None
    quality: Quality = Quality.OK
    packaged: bool = False

    def is_complete(self) -> bool: #Completion check
        return all([self.cable, self.case, self.switches, self.pcb, self.keys])

class Station(ABC): #Define station

    def __init__(self, name: str, defect_rate: float = 0.0):
        self.name = name
        self.defect_rate = defect_rate
        self.processed = 0
        self.rejected = 0

    #Station manufactures
    @abstractmethod
    def process(self, item):
        ...
    
    def possible_defect(self) -> Quality: #Real-world Errors
        if random.random() < self.defect_rate:
            return Quality.DEFECTIVE
        else:
            return Quality.OK
    
    def log(self, log_text: str) -> None: 
        print(f"[{self.name:<18}] {log_text}")

class PartMachine(Station):

    def __init__(self, part_name: str, defect_rate: float = 0.06):
        super().__init__(name=f"Make {part_name}", defect_rate=defect_rate)
        self.part_name = part_name
        self._counter = 0

    def process(self, _ignored=None) -> Part:
        self._counter += 1
        self.processed += 1
        part = Part(
            name=self.part_name,
            serial=self._counter,
            quality=self.possible_defect(),
        )
        self.log(f"Produced {part.name}#{part.serial} -> {part.quality.name}")
        return part

class QualityControl(Station): 
    
    def process(self, item: Part) -> Optional[Part]:
        self.processed += 1
        if item.quality is Quality.DEFECTIVE:
            self.rejected += 1
            self.log(f"REJECT {item.name}#{item.serial}")
            return None
        self.log(f"pass   {item.name}#{item.serial}")
        return item

class AssemblyStation(Station):
    
    def __init__(self, defect_rate: float = 0.03):
        super().__init__(name="Assembly", defect_rate=defect_rate)
        self._counter = 0

    def process(self, parts: dict) -> Keyboard:
        self._counter += 1
        self.processed += 1
        keyboard = Keyboard(
            serial=self._counter,
            keys=parts["Keys"],
            switches=parts["Switches"],
            pcb=parts["PCB"],
            case=parts["Case"],
            cable=parts["Cable"],
            quality=self.possible_defect(), 
        )
        self.log(f"assembled Keyboard#{keyboard.serial} -> {keyboard.quality.name}")
        return keyboard
    
class FinalQC(Station): 

    def process(self, keyboard: Keyboard) -> Optional[Keyboard]:
        self.processed += 1
        if not keyboard.is_complete() or keyboard.quality is Quality.DEFECTIVE:
            self.rejected += 1
            self.log(f"REJECT Keyboard#{keyboard.serial}")
            return None
        self.log(f"pass   Keyboard#{keyboard.serial}")
        return keyboard

class Packaging(Station):

    def __init__(self):
        super().__init__(name="Packaging")

    def process(self, keyboard: Keyboard) -> Keyboard:
        self.processed += 1
        keyboard.packaged = True
        self.log(f"packaged Keyboard#{keyboard.serial}")
        return keyboard
    
class ProductionLine:

    PART_NAMES = ("Keys", "PCB", "Switches", "Case", "Cable")

    def __init__(self):
        self.makers = {n: PartMachine(n) for n in self.PART_NAMES}
        self.qcs = {n: QualityControl(name=f"QC {n}") for n in self.PART_NAMES}
        
        self.bins: dict[str, Deque[Part]] = {
            n: deque() for n in self.PART_NAMES
        }
        self.assembly = AssemblyStation()
        self.final_qc = FinalQC(name="Final QC")
        self.packaging = Packaging()
        self.shipped: List[Keyboard] = []

    def _refill_bins(self) -> None:
        for name in self.PART_NAMES:
            while not self.bins[name]:
                raw = self.makers[name].process()
                inspected = self.qcs[name].process(raw)
                if inspected is not None:
                    self.bins[name].append(inspected)

    def _assemble_one(self) -> Optional[Keyboard]:
        parts = {n: self.bins[n].popleft() for n in self.PART_NAMES}
        keyboard = self.assembly.process(parts)
        keyboard = self.final_qc.process(keyboard)
        if keyboard is None:
            return None
        return self.packaging.process(keyboard)
    
    def report(self) -> None:
        print("\n=== Production report ===\n")
        all_stations: list[Station] = [
            *self.makers.values(),
            *self.qcs.values(),
            self.assembly,
            self.final_qc,
            self.packaging,
        ]
        for s in all_stations:
            print(
                f"{s.name:<18} processed={s.processed:<4} rejected={s.rejected}"
            )
        print(f"\nShipped keyboards: {len(self.shipped)}")

    def run(self, target: int) -> None:
        print(f"\nSTARTING PRODUCTION, TARGET = {target} KEYBOARDS\n")
        while len(self.shipped) < target:
            self._refill_bins()
            keyboard = self._assemble_one()
            if keyboard is not None:
                self.shipped.append(keyboard)
        self.report()

if __name__ == "__main__":
    random.seed() 
    ProductionLine().run(target=5)
    
#mod