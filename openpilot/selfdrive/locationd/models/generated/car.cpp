#include "car.h"

namespace {
#define DIM 9
#define EDIM 9
#define MEDIM 9
typedef void (*Hfun)(double *, double *, double *);

double rotational_inertia;

void set_rotational_inertia(double x){ rotational_inertia = x;}

double center_to_front;

void set_center_to_front(double x){ center_to_front = x;}

double center_to_rear;

void set_center_to_rear(double x){ center_to_rear = x;}

double stiffness_front;

void set_stiffness_front(double x){ stiffness_front = x;}

double stiffness_rear;

void set_stiffness_rear(double x){ stiffness_rear = x;}
const static double MAHA_THRESH_25 = 3.8414588206941227;
const static double MAHA_THRESH_24 = 5.991464547107981;
const static double MAHA_THRESH_30 = 3.8414588206941227;
const static double MAHA_THRESH_26 = 3.8414588206941227;
const static double MAHA_THRESH_27 = 3.8414588206941227;
const static double MAHA_THRESH_29 = 3.8414588206941227;
const static double MAHA_THRESH_28 = 3.8414588206941227;
const static double MAHA_THRESH_31 = 3.8414588206941227;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_8915787360473543346) {
   out_8915787360473543346[0] = delta_x[0] + nom_x[0];
   out_8915787360473543346[1] = delta_x[1] + nom_x[1];
   out_8915787360473543346[2] = delta_x[2] + nom_x[2];
   out_8915787360473543346[3] = delta_x[3] + nom_x[3];
   out_8915787360473543346[4] = delta_x[4] + nom_x[4];
   out_8915787360473543346[5] = delta_x[5] + nom_x[5];
   out_8915787360473543346[6] = delta_x[6] + nom_x[6];
   out_8915787360473543346[7] = delta_x[7] + nom_x[7];
   out_8915787360473543346[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_6947442446622693276) {
   out_6947442446622693276[0] = -nom_x[0] + true_x[0];
   out_6947442446622693276[1] = -nom_x[1] + true_x[1];
   out_6947442446622693276[2] = -nom_x[2] + true_x[2];
   out_6947442446622693276[3] = -nom_x[3] + true_x[3];
   out_6947442446622693276[4] = -nom_x[4] + true_x[4];
   out_6947442446622693276[5] = -nom_x[5] + true_x[5];
   out_6947442446622693276[6] = -nom_x[6] + true_x[6];
   out_6947442446622693276[7] = -nom_x[7] + true_x[7];
   out_6947442446622693276[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_3915375183282538117) {
   out_3915375183282538117[0] = 1.0;
   out_3915375183282538117[1] = 0.0;
   out_3915375183282538117[2] = 0.0;
   out_3915375183282538117[3] = 0.0;
   out_3915375183282538117[4] = 0.0;
   out_3915375183282538117[5] = 0.0;
   out_3915375183282538117[6] = 0.0;
   out_3915375183282538117[7] = 0.0;
   out_3915375183282538117[8] = 0.0;
   out_3915375183282538117[9] = 0.0;
   out_3915375183282538117[10] = 1.0;
   out_3915375183282538117[11] = 0.0;
   out_3915375183282538117[12] = 0.0;
   out_3915375183282538117[13] = 0.0;
   out_3915375183282538117[14] = 0.0;
   out_3915375183282538117[15] = 0.0;
   out_3915375183282538117[16] = 0.0;
   out_3915375183282538117[17] = 0.0;
   out_3915375183282538117[18] = 0.0;
   out_3915375183282538117[19] = 0.0;
   out_3915375183282538117[20] = 1.0;
   out_3915375183282538117[21] = 0.0;
   out_3915375183282538117[22] = 0.0;
   out_3915375183282538117[23] = 0.0;
   out_3915375183282538117[24] = 0.0;
   out_3915375183282538117[25] = 0.0;
   out_3915375183282538117[26] = 0.0;
   out_3915375183282538117[27] = 0.0;
   out_3915375183282538117[28] = 0.0;
   out_3915375183282538117[29] = 0.0;
   out_3915375183282538117[30] = 1.0;
   out_3915375183282538117[31] = 0.0;
   out_3915375183282538117[32] = 0.0;
   out_3915375183282538117[33] = 0.0;
   out_3915375183282538117[34] = 0.0;
   out_3915375183282538117[35] = 0.0;
   out_3915375183282538117[36] = 0.0;
   out_3915375183282538117[37] = 0.0;
   out_3915375183282538117[38] = 0.0;
   out_3915375183282538117[39] = 0.0;
   out_3915375183282538117[40] = 1.0;
   out_3915375183282538117[41] = 0.0;
   out_3915375183282538117[42] = 0.0;
   out_3915375183282538117[43] = 0.0;
   out_3915375183282538117[44] = 0.0;
   out_3915375183282538117[45] = 0.0;
   out_3915375183282538117[46] = 0.0;
   out_3915375183282538117[47] = 0.0;
   out_3915375183282538117[48] = 0.0;
   out_3915375183282538117[49] = 0.0;
   out_3915375183282538117[50] = 1.0;
   out_3915375183282538117[51] = 0.0;
   out_3915375183282538117[52] = 0.0;
   out_3915375183282538117[53] = 0.0;
   out_3915375183282538117[54] = 0.0;
   out_3915375183282538117[55] = 0.0;
   out_3915375183282538117[56] = 0.0;
   out_3915375183282538117[57] = 0.0;
   out_3915375183282538117[58] = 0.0;
   out_3915375183282538117[59] = 0.0;
   out_3915375183282538117[60] = 1.0;
   out_3915375183282538117[61] = 0.0;
   out_3915375183282538117[62] = 0.0;
   out_3915375183282538117[63] = 0.0;
   out_3915375183282538117[64] = 0.0;
   out_3915375183282538117[65] = 0.0;
   out_3915375183282538117[66] = 0.0;
   out_3915375183282538117[67] = 0.0;
   out_3915375183282538117[68] = 0.0;
   out_3915375183282538117[69] = 0.0;
   out_3915375183282538117[70] = 1.0;
   out_3915375183282538117[71] = 0.0;
   out_3915375183282538117[72] = 0.0;
   out_3915375183282538117[73] = 0.0;
   out_3915375183282538117[74] = 0.0;
   out_3915375183282538117[75] = 0.0;
   out_3915375183282538117[76] = 0.0;
   out_3915375183282538117[77] = 0.0;
   out_3915375183282538117[78] = 0.0;
   out_3915375183282538117[79] = 0.0;
   out_3915375183282538117[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_8434982008934914079) {
   out_8434982008934914079[0] = state[0];
   out_8434982008934914079[1] = state[1];
   out_8434982008934914079[2] = state[2];
   out_8434982008934914079[3] = state[3];
   out_8434982008934914079[4] = state[4];
   out_8434982008934914079[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_8434982008934914079[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_8434982008934914079[7] = state[7];
   out_8434982008934914079[8] = state[8];
}
void F_fun(double *state, double dt, double *out_3819147273868264887) {
   out_3819147273868264887[0] = 1;
   out_3819147273868264887[1] = 0;
   out_3819147273868264887[2] = 0;
   out_3819147273868264887[3] = 0;
   out_3819147273868264887[4] = 0;
   out_3819147273868264887[5] = 0;
   out_3819147273868264887[6] = 0;
   out_3819147273868264887[7] = 0;
   out_3819147273868264887[8] = 0;
   out_3819147273868264887[9] = 0;
   out_3819147273868264887[10] = 1;
   out_3819147273868264887[11] = 0;
   out_3819147273868264887[12] = 0;
   out_3819147273868264887[13] = 0;
   out_3819147273868264887[14] = 0;
   out_3819147273868264887[15] = 0;
   out_3819147273868264887[16] = 0;
   out_3819147273868264887[17] = 0;
   out_3819147273868264887[18] = 0;
   out_3819147273868264887[19] = 0;
   out_3819147273868264887[20] = 1;
   out_3819147273868264887[21] = 0;
   out_3819147273868264887[22] = 0;
   out_3819147273868264887[23] = 0;
   out_3819147273868264887[24] = 0;
   out_3819147273868264887[25] = 0;
   out_3819147273868264887[26] = 0;
   out_3819147273868264887[27] = 0;
   out_3819147273868264887[28] = 0;
   out_3819147273868264887[29] = 0;
   out_3819147273868264887[30] = 1;
   out_3819147273868264887[31] = 0;
   out_3819147273868264887[32] = 0;
   out_3819147273868264887[33] = 0;
   out_3819147273868264887[34] = 0;
   out_3819147273868264887[35] = 0;
   out_3819147273868264887[36] = 0;
   out_3819147273868264887[37] = 0;
   out_3819147273868264887[38] = 0;
   out_3819147273868264887[39] = 0;
   out_3819147273868264887[40] = 1;
   out_3819147273868264887[41] = 0;
   out_3819147273868264887[42] = 0;
   out_3819147273868264887[43] = 0;
   out_3819147273868264887[44] = 0;
   out_3819147273868264887[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_3819147273868264887[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_3819147273868264887[47] = -dt*stiffness_front*state[0]/state[1];
   out_3819147273868264887[48] = -dt*stiffness_front*state[0]/state[1];
   out_3819147273868264887[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_3819147273868264887[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_3819147273868264887[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_3819147273868264887[52] = dt*stiffness_front*state[0]/state[1];
   out_3819147273868264887[53] = -9.8100000000000005*dt;
   out_3819147273868264887[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_3819147273868264887[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_3819147273868264887[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_3819147273868264887[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_3819147273868264887[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_3819147273868264887[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_3819147273868264887[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_3819147273868264887[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_3819147273868264887[62] = 0;
   out_3819147273868264887[63] = 0;
   out_3819147273868264887[64] = 0;
   out_3819147273868264887[65] = 0;
   out_3819147273868264887[66] = 0;
   out_3819147273868264887[67] = 0;
   out_3819147273868264887[68] = 0;
   out_3819147273868264887[69] = 0;
   out_3819147273868264887[70] = 1;
   out_3819147273868264887[71] = 0;
   out_3819147273868264887[72] = 0;
   out_3819147273868264887[73] = 0;
   out_3819147273868264887[74] = 0;
   out_3819147273868264887[75] = 0;
   out_3819147273868264887[76] = 0;
   out_3819147273868264887[77] = 0;
   out_3819147273868264887[78] = 0;
   out_3819147273868264887[79] = 0;
   out_3819147273868264887[80] = 1;
}
void h_25(double *state, double *unused, double *out_303213511435387109) {
   out_303213511435387109[0] = state[6];
}
void H_25(double *state, double *unused, double *out_2764320936553766794) {
   out_2764320936553766794[0] = 0;
   out_2764320936553766794[1] = 0;
   out_2764320936553766794[2] = 0;
   out_2764320936553766794[3] = 0;
   out_2764320936553766794[4] = 0;
   out_2764320936553766794[5] = 0;
   out_2764320936553766794[6] = 1;
   out_2764320936553766794[7] = 0;
   out_2764320936553766794[8] = 0;
}
void h_24(double *state, double *unused, double *out_7477436593008546893) {
   out_7477436593008546893[0] = state[4];
   out_7477436593008546893[1] = state[5];
}
void H_24(double *state, double *unused, double *out_591671337548267228) {
   out_591671337548267228[0] = 0;
   out_591671337548267228[1] = 0;
   out_591671337548267228[2] = 0;
   out_591671337548267228[3] = 0;
   out_591671337548267228[4] = 1;
   out_591671337548267228[5] = 0;
   out_591671337548267228[6] = 0;
   out_591671337548267228[7] = 0;
   out_591671337548267228[8] = 0;
   out_591671337548267228[9] = 0;
   out_591671337548267228[10] = 0;
   out_591671337548267228[11] = 0;
   out_591671337548267228[12] = 0;
   out_591671337548267228[13] = 0;
   out_591671337548267228[14] = 1;
   out_591671337548267228[15] = 0;
   out_591671337548267228[16] = 0;
   out_591671337548267228[17] = 0;
}
void h_30(double *state, double *unused, double *out_146026843084257964) {
   out_146026843084257964[0] = state[4];
}
void H_30(double *state, double *unused, double *out_5282653895061015421) {
   out_5282653895061015421[0] = 0;
   out_5282653895061015421[1] = 0;
   out_5282653895061015421[2] = 0;
   out_5282653895061015421[3] = 0;
   out_5282653895061015421[4] = 1;
   out_5282653895061015421[5] = 0;
   out_5282653895061015421[6] = 0;
   out_5282653895061015421[7] = 0;
   out_5282653895061015421[8] = 0;
}
void h_26(double *state, double *unused, double *out_5108406840765551196) {
   out_5108406840765551196[0] = state[7];
}
void H_26(double *state, double *unused, double *out_977182382320289430) {
   out_977182382320289430[0] = 0;
   out_977182382320289430[1] = 0;
   out_977182382320289430[2] = 0;
   out_977182382320289430[3] = 0;
   out_977182382320289430[4] = 0;
   out_977182382320289430[5] = 0;
   out_977182382320289430[6] = 0;
   out_977182382320289430[7] = 1;
   out_977182382320289430[8] = 0;
}
void h_27(double *state, double *unused, double *out_2578742329048439243) {
   out_2578742329048439243[0] = state[3];
}
void H_27(double *state, double *unused, double *out_3107890583260590510) {
   out_3107890583260590510[0] = 0;
   out_3107890583260590510[1] = 0;
   out_3107890583260590510[2] = 0;
   out_3107890583260590510[3] = 1;
   out_3107890583260590510[4] = 0;
   out_3107890583260590510[5] = 0;
   out_3107890583260590510[6] = 0;
   out_3107890583260590510[7] = 0;
   out_3107890583260590510[8] = 0;
}
void h_29(double *state, double *unused, double *out_9166570255524734406) {
   out_9166570255524734406[0] = state[1];
}
void H_29(double *state, double *unused, double *out_5792885239375407605) {
   out_5792885239375407605[0] = 0;
   out_5792885239375407605[1] = 1;
   out_5792885239375407605[2] = 0;
   out_5792885239375407605[3] = 0;
   out_5792885239375407605[4] = 0;
   out_5792885239375407605[5] = 0;
   out_5792885239375407605[6] = 0;
   out_5792885239375407605[7] = 0;
   out_5792885239375407605[8] = 0;
}
void h_28(double *state, double *unused, double *out_3182058213724916760) {
   out_3182058213724916760[0] = state[0];
}
void H_28(double *state, double *unused, double *out_710486222305877031) {
   out_710486222305877031[0] = 1;
   out_710486222305877031[1] = 0;
   out_710486222305877031[2] = 0;
   out_710486222305877031[3] = 0;
   out_710486222305877031[4] = 0;
   out_710486222305877031[5] = 0;
   out_710486222305877031[6] = 0;
   out_710486222305877031[7] = 0;
   out_710486222305877031[8] = 0;
}
void h_31(double *state, double *unused, double *out_6060380466866428752) {
   out_6060380466866428752[0] = state[8];
}
void H_31(double *state, double *unused, double *out_1603390484553640906) {
   out_1603390484553640906[0] = 0;
   out_1603390484553640906[1] = 0;
   out_1603390484553640906[2] = 0;
   out_1603390484553640906[3] = 0;
   out_1603390484553640906[4] = 0;
   out_1603390484553640906[5] = 0;
   out_1603390484553640906[6] = 0;
   out_1603390484553640906[7] = 0;
   out_1603390484553640906[8] = 1;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_25, H_25, NULL, in_z, in_R, in_ea, MAHA_THRESH_25);
}
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<2, 3, 0>(in_x, in_P, h_24, H_24, NULL, in_z, in_R, in_ea, MAHA_THRESH_24);
}
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_30, H_30, NULL, in_z, in_R, in_ea, MAHA_THRESH_30);
}
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_26, H_26, NULL, in_z, in_R, in_ea, MAHA_THRESH_26);
}
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_27, H_27, NULL, in_z, in_R, in_ea, MAHA_THRESH_27);
}
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_29, H_29, NULL, in_z, in_R, in_ea, MAHA_THRESH_29);
}
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_28, H_28, NULL, in_z, in_R, in_ea, MAHA_THRESH_28);
}
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_31, H_31, NULL, in_z, in_R, in_ea, MAHA_THRESH_31);
}
void car_err_fun(double *nom_x, double *delta_x, double *out_8915787360473543346) {
  err_fun(nom_x, delta_x, out_8915787360473543346);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_6947442446622693276) {
  inv_err_fun(nom_x, true_x, out_6947442446622693276);
}
void car_H_mod_fun(double *state, double *out_3915375183282538117) {
  H_mod_fun(state, out_3915375183282538117);
}
void car_f_fun(double *state, double dt, double *out_8434982008934914079) {
  f_fun(state,  dt, out_8434982008934914079);
}
void car_F_fun(double *state, double dt, double *out_3819147273868264887) {
  F_fun(state,  dt, out_3819147273868264887);
}
void car_h_25(double *state, double *unused, double *out_303213511435387109) {
  h_25(state, unused, out_303213511435387109);
}
void car_H_25(double *state, double *unused, double *out_2764320936553766794) {
  H_25(state, unused, out_2764320936553766794);
}
void car_h_24(double *state, double *unused, double *out_7477436593008546893) {
  h_24(state, unused, out_7477436593008546893);
}
void car_H_24(double *state, double *unused, double *out_591671337548267228) {
  H_24(state, unused, out_591671337548267228);
}
void car_h_30(double *state, double *unused, double *out_146026843084257964) {
  h_30(state, unused, out_146026843084257964);
}
void car_H_30(double *state, double *unused, double *out_5282653895061015421) {
  H_30(state, unused, out_5282653895061015421);
}
void car_h_26(double *state, double *unused, double *out_5108406840765551196) {
  h_26(state, unused, out_5108406840765551196);
}
void car_H_26(double *state, double *unused, double *out_977182382320289430) {
  H_26(state, unused, out_977182382320289430);
}
void car_h_27(double *state, double *unused, double *out_2578742329048439243) {
  h_27(state, unused, out_2578742329048439243);
}
void car_H_27(double *state, double *unused, double *out_3107890583260590510) {
  H_27(state, unused, out_3107890583260590510);
}
void car_h_29(double *state, double *unused, double *out_9166570255524734406) {
  h_29(state, unused, out_9166570255524734406);
}
void car_H_29(double *state, double *unused, double *out_5792885239375407605) {
  H_29(state, unused, out_5792885239375407605);
}
void car_h_28(double *state, double *unused, double *out_3182058213724916760) {
  h_28(state, unused, out_3182058213724916760);
}
void car_H_28(double *state, double *unused, double *out_710486222305877031) {
  H_28(state, unused, out_710486222305877031);
}
void car_h_31(double *state, double *unused, double *out_6060380466866428752) {
  h_31(state, unused, out_6060380466866428752);
}
void car_H_31(double *state, double *unused, double *out_1603390484553640906) {
  H_31(state, unused, out_1603390484553640906);
}
void car_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
void car_set_rotational_inertia(double x) {
  set_rotational_inertia(x);
}
void car_set_center_to_front(double x) {
  set_center_to_front(x);
}
void car_set_center_to_rear(double x) {
  set_center_to_rear(x);
}
void car_set_stiffness_front(double x) {
  set_stiffness_front(x);
}
void car_set_stiffness_rear(double x) {
  set_stiffness_rear(x);
}
}

const EKF car = {
  .name = "car",
  .kinds = { 25, 24, 30, 26, 27, 29, 28, 31 },
  .feature_kinds = {  },
  .f_fun = car_f_fun,
  .F_fun = car_F_fun,
  .err_fun = car_err_fun,
  .inv_err_fun = car_inv_err_fun,
  .H_mod_fun = car_H_mod_fun,
  .predict = car_predict,
  .hs = {
    { 25, car_h_25 },
    { 24, car_h_24 },
    { 30, car_h_30 },
    { 26, car_h_26 },
    { 27, car_h_27 },
    { 29, car_h_29 },
    { 28, car_h_28 },
    { 31, car_h_31 },
  },
  .Hs = {
    { 25, car_H_25 },
    { 24, car_H_24 },
    { 30, car_H_30 },
    { 26, car_H_26 },
    { 27, car_H_27 },
    { 29, car_H_29 },
    { 28, car_H_28 },
    { 31, car_H_31 },
  },
  .updates = {
    { 25, car_update_25 },
    { 24, car_update_24 },
    { 30, car_update_30 },
    { 26, car_update_26 },
    { 27, car_update_27 },
    { 29, car_update_29 },
    { 28, car_update_28 },
    { 31, car_update_31 },
  },
  .Hes = {
  },
  .sets = {
    { "rotational_inertia", car_set_rotational_inertia },
    { "center_to_front", car_set_center_to_front },
    { "center_to_rear", car_set_center_to_rear },
    { "stiffness_front", car_set_stiffness_front },
    { "stiffness_rear", car_set_stiffness_rear },
  },
  .extra_routines = {
  },
};

ekf_lib_init(car)
