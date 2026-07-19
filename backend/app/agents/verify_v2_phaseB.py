"""Phase B Exit Gate Verification.

Runs all Phase B checks in order to verify that the entire workbench
(Phase B1 through B7) works as expected.
"""

import sys
import importlib

# Phase B verify scripts in order
PHASE_B_SCRIPTS = [
    "app.agents.verify_v2_phaseB1",
    "app.agents.verify_v2_phaseB2",
    "app.agents.verify_v2_phaseB3",
    "app.agents.verify_v2_phaseB4",
    "app.agents.verify_v2_phaseB5",
    "app.agents.verify_v2_phaseB5b_ia",
    "app.agents.verify_v2_phaseB5b_persona",
    "app.agents.verify_v2_phaseB5b_stories",
    "app.agents.verify_v2_phaseB5b_wireframe",
    "app.agents.verify_v2_phaseB6",
    "app.agents.verify_v2_phaseB7",
]

def main():
    print("==================================================")
    print("Running Phase B Exit Gate Verification")
    print("==================================================\n")
    
    for script_module in PHASE_B_SCRIPTS:
        print(f"--- Running {script_module} ---")
        try:
            module = importlib.import_module(script_module)
            module.main()
        except Exception as e:
            print(f"\nFAILED in {script_module}: {e}")
            sys.exit(1)
        print()
    
    print("==================================================")
    print("ALL PHASE B CHECKS PASSED!")
    print("Phase B is green.")
    print("==================================================")

if __name__ == "__main__":
    main()
