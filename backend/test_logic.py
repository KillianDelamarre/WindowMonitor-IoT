"""
Unit tests for decision logic and validation
"""
import pytest
from validation import validate_reading
from app import calculate_recommendation, current_state

#reset state before each test
@pytest.fixture(autouse=True)
def reset_state():
    """Reset global state before each test"""
    import app
    app.current_state = "UNKNOWN"
    app.current_reason = ""
    app.pending_state = None
    app.pending_since = None
    app.pending_reason = ""
    yield

class TestValidation:
    """Test sensor validation logic"""
    
    def test_valid_reading(self):
        """Test that valid readings pass validation"""
        result = validate_reading(70.0, 50.0, 600)
        
        assert result['valid'] == True
        assert result['health'] == 'good'
        assert len(result['issues']) == 0
    
    def test_temperature_out_of_range(self):
        """Test that out-of-range temperature is detected"""
        result = validate_reading(200.0, 50.0, 600)
        
        assert result['valid'] == False
        assert result['health'] == 'degraded'
        assert 'Temperature out of range' in result['issues'][0]
    
    def test_humidity_out_of_range(self):
        """Test that out-of-range humidity is detected"""
        result = validate_reading(70.0, 150.0, 600)
        
        assert result['valid'] == False
        assert 'Humidity out of range' in result['issues'][0]
    
    def test_air_quality_out_of_range(self):
        """Test that out-of-range air quality is detected"""
        result = validate_reading(70.0, 50.0, 5000)
        
        assert result['valid'] == False
        assert 'Air Quality out of range' in result['issues'][0]


class TestHysteresis:
    """Test hysteresis decision logic"""
    
    def test_initial_state_close_on_bad_conditions(self):
        """Test that UNKNOWN state closes on bad conditions"""
        result = calculate_recommendation(85, 50, 400)  #temp too high - AQ poor
        
        assert result['recommendation'] == 'CLOSE'
        assert 'Temperature too high' in result['reason']
    
    def test_initial_state_open_on_good_conditions(self):
        """Test that UNKNOWN state opens on good conditions"""
        result = calculate_recommendation(70, 50, 600)  #everything good
        
        assert result['recommendation'] == 'OPEN'
        assert result['reason'] == 'All conditions favorable'
    
    def test_hysteresis_prevents_flip_flop_when_open(self):
        """Test that small changes don't trigger flip when OPEN"""
        import app
        app.current_state = "OPEN"
        
        #slightly bad conditions (still in window)
        result = calculate_recommendation(75, 50, 600)  #just below theshold but still in window
        
        assert result['recommendation'] == 'OPEN'  #should remain open
    
    def test_hysteresis_closes_on_clearly_bad_conditions(self):
        """Test that clearly bad conditions trigger CLOSE from OPEN once held"""
        import app
        app.current_state = "OPEN"

        #clear bad condition - starts pending, commits after the hold time
        result = calculate_recommendation(85, 50, 400, now=0)  #too hot
        assert result['recommendation'] == 'OPEN'
        assert result['pending']['recommendation'] == 'CLOSE'

        result = calculate_recommendation(85, 50, 400, now=app.MIN_HOLD_SECONDS)
        assert result['recommendation'] == 'CLOSE'
        assert 'pending' not in result

    def test_open_stays_open_inside_band(self):
        """OPEN only closes past TEMP_MAX + window (80), so 79 stays open"""
        import app
        app.current_state = "OPEN"

        result = calculate_recommendation(79, 50, 600, now=0)
        assert result['recommendation'] == 'OPEN'
        assert 'pending' not in result

    def test_close_stays_closed_inside_band(self):
        """CLOSE only opens below TEMP_MAX - window (76), so 77 stays closed"""
        import app
        app.current_state = "CLOSE"

        result = calculate_recommendation(77, 50, 600, now=0)
        assert result['recommendation'] == 'CLOSE'
        assert 'pending' not in result

    def test_hovering_at_threshold_never_flips(self):
        """Temp hovering 77.9 / 78 / 78.1 forever never flips either state"""
        import app
        for start in ("OPEN", "CLOSE"):
            app.current_state = start
            app.pending_state = None
            for i, t in enumerate([77.9, 78.0, 78.1] * 100):
                result = calculate_recommendation(t, 50, 600, now=i * 10)
                assert result['recommendation'] == start
                assert 'pending' not in result


class TestHoldTime:
    """Test that a state change has to hold for MIN_HOLD_SECONDS"""

    def test_no_flip_before_hold_time(self):
        import app
        app.current_state = "OPEN"

        calculate_recommendation(85, 50, 600, now=0)
        result = calculate_recommendation(85, 50, 600, now=app.MIN_HOLD_SECONDS - 1)
        assert result['recommendation'] == 'OPEN'
        assert result['pending']['seconds_remaining'] == 1

    def test_brief_spike_resets_timer(self):
        """A spike that drops back before the hold time cancels the change"""
        import app
        app.current_state = "OPEN"

        calculate_recommendation(85, 50, 600, now=0)       #spike starts
        result = calculate_recommendation(75, 50, 600, now=60)  #back to normal
        assert 'pending' not in result

        calculate_recommendation(85, 50, 600, now=100)     #spike again - timer restarts
        result = calculate_recommendation(85, 50, 600, now=200)  #only 100s held
        assert result['recommendation'] == 'OPEN'

        result = calculate_recommendation(85, 50, 600, now=100 + app.MIN_HOLD_SECONDS)
        assert result['recommendation'] == 'CLOSE'

    def test_reopen_also_needs_hold(self):
        import app
        app.current_state = "CLOSE"

        result = calculate_recommendation(70, 50, 600, now=0)
        assert result['recommendation'] == 'CLOSE'
        assert result['pending']['recommendation'] == 'OPEN'

        result = calculate_recommendation(70, 50, 600, now=app.MIN_HOLD_SECONDS)
        assert result['recommendation'] == 'OPEN'
        assert result['reason'] == 'All conditions favorable'


class TestStatsCalculation:
    """Test statistics calculation"""
    
    def test_filters_invalid_readings(self):
        """Test that invalid readings are excluded from stats"""
        #would need to mock get_recent_readings
        #for now testing the filtering logic directly
        
        readings = [
            {'temperature': 70, 'humidity': 50, 'air_quality': 600, 'is_valid': True},
            {'temperature': 200, 'humidity': 50, 'air_quality': 600, 'is_valid': False},
            {'temperature': 72, 'humidity': 52, 'air_quality': 620, 'is_valid': True}
        ]
        
        valid_readings = [r for r in readings if r.get('is_valid', True)]
        temps = [r['temperature'] for r in valid_readings]
        
        assert len(valid_readings) == 2  #only 2 valid readings
        assert 200 not in temps  #invalid temp excluded
        assert sum(temps) / len(temps) == 71  #average of 70 and 72