/** Compute feature: the view of machines, environments and who may use them (the patch bay). */
import { registerView } from '../../app/registry';
import { ComputeView } from './ComputeView';
import './compute.css';
import './slurm.css';
import './kinds.css';
import './config.css';

// The id stays `bridges`: links that opened the old Bridges tab open this view.
registerView({
  id: 'bridges',
  title: 'Compute',
  placement: 'fullscreen',
  zone: 'area',
  order: 55,
  component: ComputeView,
});
