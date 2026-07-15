from typing import Dict, Any, List

# Multi-brand design systems database representation
DESIGN_SYSTEMS: Dict[str, Dict[str, Any]] = {
    "aurabank": {
        "brand_name": "AuraBank",
        "tokens": {
            "colors": {
                "primary": "hsl(265, 85%, 65%)",      # Soft purple
                "secondary": "hsl(172, 80%, 45%)",    # Teal accent
                "background": "hsl(224, 25%, 8%)",
                "surface": "hsl(224, 20%, 12%)",
                "text": "hsl(210, 40%, 98%)"
            },
            "typography": {
                "font_family": "Plus Jakarta Sans, sans-serif",
                "base_size": "16px",
                "scale": "friendly-rounded"
            },
            "borders": {
                "radius_button": "12px",
                "radius_card": "20px",
                "width": "1px"
            },
            "layout": {
                "density": "comfortable",
                "spacing_base": "8px"
            }
        },
        "components": {
            "button": {
                "styles": {
                    "padding": "12px 24px",
                    "font_weight": "600",
                    "text_transform": "none",
                    "shadow": "0 4px 15px rgba(170, 59, 255, 0.25)"
                },
                "variants": ["primary", "secondary", "ghost"]
            },
            "input": {
                "styles": {
                    "padding": "14px 16px",
                    "border_radius": "10px",
                    "focus_ring": "2px solid hsl(265, 85%, 65%)"
                }
            },
            "card": {
                "styles": {
                    "padding": "24px",
                    "shadow": "0 8px 30px rgba(0,0,0,0.15)",
                    "backdrop_blur": "16px"
                }
            }
        },
        "business_rules": {
            "max_deposit_limit": 10000,
            "security_mode": "two-step-verification",
            "inline_validation": True
        }
    },
    "apexcapital": {
        "brand_name": "ApexCapital",
        "tokens": {
            "colors": {
                "primary": "hsl(215, 60%, 40%)",      # Steel Blue
                "secondary": "hsl(145, 65%, 40%)",    # Performance Green
                "background": "hsl(220, 20%, 6%)",
                "surface": "hsl(220, 15%, 10%)",
                "text": "hsl(210, 20%, 95%)"
            },
            "typography": {
                "font_family": "JetBrains Mono, monospace",
                "base_size": "13px",
                "scale": "dense-monospaced"
            },
            "borders": {
                "radius_button": "2px",
                "radius_card": "4px",
                "width": "1px"
            },
            "layout": {
                "density": "compact",
                "spacing_base": "4px"
            }
        },
        "components": {
            "button": {
                "styles": {
                    "padding": "6px 12px",
                    "font_weight": "500",
                    "text_transform": "uppercase",
                    "shadow": "none"
                },
                "variants": ["primary", "secondary", "danger"]
            },
            "input": {
                "styles": {
                    "padding": "8px 10px",
                    "border_radius": "2px",
                    "focus_ring": "1px solid hsl(215, 60%, 40%)"
                }
            },
            "card": {
                "styles": {
                    "padding": "12px",
                    "shadow": "none",
                    "backdrop_blur": "none"
                }
            }
        },
        "business_rules": {
            "max_deposit_limit": 5000000,
            "security_mode": "hardware-mfa",
            "inline_validation": False
        }
    }
}

def get_design_system(brand_id: str) -> Dict[str, Any]:
    """Retrieves design tokens, component library, and business rules for the target brand."""
    normalized_id = brand_id.lower().strip()
    if normalized_id not in DESIGN_SYSTEMS:
        raise ValueError(f"Brand '{brand_id}' not found. Supported brands: {list(DESIGN_SYSTEMS.keys())}")
    return DESIGN_SYSTEMS[normalized_id]

def validate_against_rules(brand_id: str, flow_data: Dict[str, Any]) -> List[str]:
    """
    Validates transactional parameters or screen components in a flow design
    against brand-specific constraints and business rules.
    """
    errors = []
    ds = get_design_system(brand_id)
    rules = ds["business_rules"]
    
    # Validation rule check: Check deposit limit restrictions
    if "deposit_amount" in flow_data:
        amount = flow_data["deposit_amount"]
        max_limit = rules["max_deposit_limit"]
        if amount > max_limit:
            errors.append(
                f"Deposit limit exceeded! {ds['brand_name']} allows a maximum deposit of "
                f"${max_limit:,}, but requested transfer was ${amount:,}."
            )
            
    # Validation rule check: Check if appropriate security is referenced in flow stages
    if "security_steps" in flow_data:
        steps = flow_data["security_steps"]
        required_security = rules["security_mode"]
        if required_security not in steps:
            errors.append(
                f"Security compliance violation! {ds['brand_name']} requires '{required_security}' "
                f"mechanism in user steps, but found verification steps: {steps}."
            )
            
    return errors

def generate_high_fidelity_spec(brand_id: str, page_name: str, elements: List[str]) -> Dict[str, Any]:
    """
    Simulates mapping wireframe elements to final high-fidelity layouts based on active brand tokens and components.
    """
    ds = get_design_system(brand_id)
    tokens = ds["tokens"]
    components = ds["components"]
    
    styles = {
        "container_bg": tokens["colors"]["background"],
        "text_color": tokens["colors"]["text"],
        "font_family": tokens["typography"]["font_family"],
        "layout_density": tokens["layout"]["density"]
    }
    
    compiled_elements = []
    for el in elements:
        if el == "button":
            compiled_elements.append({
                "element": "Button",
                "radius": tokens["borders"]["radius_button"],
                "padding": components["button"]["styles"]["padding"],
                "font_weight": components["button"]["styles"]["font_weight"],
                "shadow": components["button"]["styles"]["shadow"],
                "primary_color": tokens["colors"]["primary"]
            })
        elif el == "input":
            compiled_elements.append({
                "element": "Input",
                "radius": components["input"]["styles"]["border_radius"],
                "padding": components["input"]["styles"]["padding"],
                "border": f"{tokens['borders']['width']} solid {tokens['colors']['primary']}"
            })
        elif el == "card" or el == "panel":
            compiled_elements.append({
                "element": "Card",
                "radius": tokens["borders"]["radius_card"],
                "padding": components["card"]["styles"]["padding"],
                "shadow": components["card"]["styles"]["shadow"]
            })
            
    return {
        "page_name": page_name,
        "brand": ds["brand_name"],
        "global_styles": styles,
        "ui_components": compiled_elements
    }
